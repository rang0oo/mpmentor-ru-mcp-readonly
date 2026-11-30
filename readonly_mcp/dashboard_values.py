"""Additional checked metric projections; no API reads and no allocation guesses."""
from decimal import Decimal
from datetime import timedelta,timezone
from readonly_mcp.marketplace_time import parse_timestamp


def extra_value(bundle,spec,rows,filters,orders_complete):
    identifier=spec['id'];basis=spec['date_basis'][bundle.market];selected={r['sku'] for r in rows}
    out=dict(value=None,refs=[],checks={},reason='adapter_not_connected',missing=[],as_of=None,day=None)
    def checked(value,refs,checks):out.update(value=str(value) if value is not None else None,refs=refs,checks=checks);return out
    if identifier in ('inventory_asset_value','cash','liabilities','business_value'):
        out['reason']='Нужен полный подтверждённый реестр точной даты и отсутствие пересечений'
        if filters.active():return out
        from readonly_mcp.business_valuation import cached_view
        from readonly_mcp.dashboard_contract import SourceRef
        balance=cached_view(bundle)
        category={'inventory_asset_value':'inventory','cash':'cash','liabilities':'liabilities'}.get(identifier)
        value=balance['categories'][category]['amount'] if category else balance['net_assets_rub']
        if value is None:return out
        day=str(bundle.end)
        ref=SourceRef(source='local_user',market=bundle.market,cabinet=bundle.cabinet,record_type='snapshot',record_id=balance['input_snapshot_id'],dataset='valuation_inputs_v1',date_from=day,date_to=day,date_basis='balance_at',retrieved_at=balance['retrieved_at'],user_confirmed=True)
        out.update(as_of=day,precision='day',day=bundle.end)
        return checked(value,[ref],{k:'passed' for k in spec['required_checks']})
    ad=bundle.ad;ads=ad.get('summary',{});ad_ok='ad_raw' in bundle.records and ads.get('control_complete') is True and ads.get('control_reconciliation_complete') is True
    expense=ads.get('expense_rub')
    if filters.active():
        ar={r['sku']:r for r in ad.get('products',[])}
        values=[ar.get(s,{}).get('expense_rub','0' if ads.get('allocation_complete') else None) for s in selected]
        expense=str(sum((Decimal(v) for v in values),Decimal(0))) if ads.get('allocation_complete') and all(v is not None for v in values) else None
    if identifier in ('advertising_stat_expense','drr_orders_percent'):
        out['reason']='Рекламный контроль или полное распределение недоступны'
        if not ad_ok or expense is None:return out
        checks={'source_complete':'passed','advertising_reconciled':'passed'}
        if filters.active():checks['ad_allocation_complete']='passed'
        if identifier=='advertising_stat_expense':return checked(expense,[bundle.ref('ad_raw',basis)],checks)
        history=bundle.current_history().get('rows',{})
        if not orders_complete:return out
        total=sum((Decimal(r['ordered_rub']) for sku,r in history.items() if not filters.active() or sku in selected),Decimal(0))
        if total<=0:out['reason']='Нулевая база заказов для ДРР';return out
        checks.update(calendar_window_aligned='passed',denominator_positive='passed')
        return checked(Decimal(expense)*100/total,[bundle.ref('funnel',basis),bundle.ref('ad_raw','advert_stat_date','numerator')],checks)
    if identifier=='advertising_financial_expense':
        bridge=bundle.rnp.get('financial_bridge',{});s=bridge.get('summary',{})
        out['reason']='Нет сверенного признания рекламы в этой версии финансов'
        if not bundle.finance_complete() or bridge.get('snapshot_ids',{}).get('financial')!=bundle.records.get('finance',({},))[0].get('id'):return out
        if not s.get('financial_source_reconciled') or not s.get('financial_advertising_classification_complete'):return out
        value=s.get('financial_advertising_rub')
        if filters.active():
            lines=bridge.get('financial_lines',[])
            if any(r.get('sku') is None and Decimal(r['expense_rub'])!=0 for r in lines):return out
            value=sum((Decimal(r['expense_rub']) for r in lines if r.get('sku') in selected),Decimal(0))
        return checked(value,[bundle.ref('finance',basis)],{'source_complete':'passed','financial_reconciled':'passed','advertising_classification_complete':'passed'})
    if identifier in ('cohort_buyouts','cohort_cancellations','cohort_pending','buyout_share_of_orders','buyout_resolved_percent'):
        out['reason']='Недоступна согласованная заказная когорта'
        if not orders_complete or bundle.rnp.get('quality',{}).get('cohort_status') not in ('native_order_cohort','exact_posting_sku_join_with_analytics_quantity_check'):return out
        if any(not r.get('funnel',{}).get('cohort_consistent') for r in rows):return out
        totals={k:sum((Decimal(str(r['funnel'][k])) for r in rows),Decimal(0)) for k in ('cohort_buyouts','cohort_cancellations','pending_units','ordered_units')}
        checks={'source_complete':'passed','cohort_consistent':'passed'}
        if identifier in ('cohort_buyouts','cohort_cancellations','cohort_pending'):value=totals['pending_units' if identifier=='cohort_pending' else identifier]
        else:
            denominator=totals['ordered_units'] if identifier=='buyout_share_of_orders' else totals['cohort_buyouts']+totals['cohort_cancellations']
            if denominator<=0:out['reason']='Нулевая база когорты';return out
            checks['denominator_positive']='passed';value=totals['cohort_buyouts']*100/denominator
        return checked(value,[bundle.ref('funnel',basis)],checks)
    if identifier=='calendar_daily_orders':
        if not orders_complete:return out
        history=bundle.current_history()['rows'];days=(bundle.end-bundle.start).days+1
        value=sum((Decimal(r['ordered_units']) for sku,r in history.items() if not filters.active() or sku in selected),Decimal(0))/days
        return checked(value,[bundle.ref('funnel',basis)],{'source_complete':'passed','denominator_positive':'passed'})
    if identifier in ('available_stock','reserved_stock','days_cover_observed','supply_recommended_units'):
        out['reason']='Недоступны основные запасы части выбранных SKU или история спроса'
        stock=bundle.stock
        if not stock.get('quality',{}).get('primary_source_complete'):return out
        stamp=bundle.stock_observed_to()
        if not stamp:return out
        day=parse_timestamp(stamp).astimezone(timezone(timedelta(hours=3))).date()
        out.update(day=day,as_of=stamp)
        positions={};primary='fbw' if bundle.market=='wb' else 'fbo'
        for r in stock['rows']:
            if r['scheme']==primary:positions.setdefault(r['sku'],[]).append(r)
        if not selected or any(s not in positions for s in selected):return out
        refs=[bundle.ref('stock',basis,start=day,end=day)]
        checks={'stock_source_complete':'passed','stock_scope_consistent':'passed'}
        if identifier=='reserved_stock':
            values=[r.get('reserved') for s in selected for r in positions[s]]
            if any(v is None for v in values):return out
            value=sum(values)
        else:value=sum(r['available'] for s in selected for r in positions[s])
        if identifier=='days_cover_observed':
            if bundle.end>=day or not orders_complete:return out
            orders=sum(Decimal(r.get('funnel',{}).get('ordered_units') or 0) for r in rows)
            if orders<=0:out['reason']='Нет наблюдаемой скорости заказов';return out
            value=Decimal(value)/(orders/((bundle.end-bundle.start).days+1))
            refs.append(bundle.ref('funnel','order_date','denominator'));checks.update(demand_window_explicit='passed',denominator_positive='passed')
            out['reason']='Оценка без коррекции дней отсутствия и без разделения спроса по схемам'
        if identifier=='supply_recommended_units':return out
        return checked(value,refs,checks)
    return out
