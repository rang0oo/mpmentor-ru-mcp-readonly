"""Checked adaptation of existing native components to the dashboard contract."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from readonly_mcp.dashboard_contract import MetricValue,MetricContext,DashboardData,PeriodWindow
from readonly_mcp.dashboard_metrics import metric_definitions,metric_definition
from readonly_mcp.dashboard_sources import NativeBundle
from readonly_mcp.dashboard_values import extra_value
from readonly_mcp.dashboard_profit import profit_value,evidence
from readonly_mcp.dashboard_details import advertising_view
from readonly_mcp.dashboard_alert_facts import analyze_alerts
from readonly_mcp.dashboard_alert_settings import load_thresholds
from readonly_mcp.dashboard_matrix import product_matrix
from readonly_mcp.dashboard_inventory import inventory_view
from readonly_mcp.business_valuation import cached_view,stock_cost_candidate
from readonly_mcp.dashboard_contract import MetricFilters


def number(value):return Decimal(str(value)) if value is not None else None


def select_rows(rows,filters):
    if not filters.active():return rows,True
    selected=[];complete=True
    for row in rows:
        if filters.skus and row['sku'] not in filters.skus:continue
        if filters.brands:
            if row.get('brand') is None:complete=False;continue
            if row['brand'] not in filters.brands:continue
        identity=row.get('identity') or {}
        article=row.get('article') or (identity.get('parent_article') if identity.get('status')=='confirmed' else None)
        if filters.seller_articles:
            if not article:complete=False;continue
            if article not in filters.seller_articles:continue
        selected.append(row)
    if filters.skus and not set(filters.skus)<={r['sku'] for r in rows}:complete=False
    if filters.seller_articles and not selected:complete=False
    return selected,complete


def adapt_period(bundle,filters):
    market=bundle.market;cabinet=bundle.cabinet;start=bundle.start;end=bundle.end
    owned={r['sku']:r for r in bundle.rnp.get('products',[])}
    for row in bundle.inventory.get('products',[]):
        if row['sku'] not in owned:owned[row['sku']]=dict(sku=row['sku'],article=row.get('article'),name=row.get('name'),identity=row.get('identity',{}))
    rows,filter_complete=select_rows(list(owned.values()),filters)
    history=bundle.current_history();hrows=history.get('rows',{})
    orders_complete='funnel' in bundle.records and history.get('complete') is True and all(r.get('ordered_units') is not None and r.get('ordered_rub') is not None for r in hrows.values())
    fin_ok=bundle.finance_complete();summary=bundle.profit.get('summary',{});ledger=bundle.finance.get('summary',{})
    selected={r['sku'] for r in rows};metrics=[];product_view=[]
    def total(field):
        if not orders_complete:return None
        if filters.active():return str(sum((number(hrows.get(s,{}).get(field,'0')) for s in selected),Decimal(0)))
        return str(sum((number(r[field]) for r in hrows.values()),Decimal(0)))
    def fin_amount(field):
        if not fin_ok:return None
        if not filters.active():return summary.get(field)
        if number(ledger.get('unallocated',{}).get('by_category',{}).get('sales','0'))!=0:return None
        return str(sum((number(bundle.profit.get('by_sku',{}).get(s,{}).get(field,'0')) for s in selected),Decimal(0))) if field=='revenue' else None
    for spec in metric_definitions():
        basis=spec['date_basis'][market];ctx=MetricContext(market=market,cabinet=cabinet,date_from=str(start),date_to=str(end),date_basis=basis,
            scope='selection' if filters.active() else 'cabinet',filters=filters)
        value=None;refs=[];checks={};missing=[];reason='adapter_not_connected';status='unavailable';as_of=None;precision='timestamp'
        identifier=spec['id']
        if market not in spec['markets']:status='not_applicable';reason='Показатель не относится к этой площадке'
        elif filters.active() and not filter_complete:reason='Фильтр не подтверждён данными каталога'
        elif identifier in ('ordered_amount','ordered_units') and orders_complete:
            value=total('ordered_rub' if identifier=='ordered_amount' else 'ordered_units');refs=[bundle.ref('funnel',basis)];checks={'source_complete':'passed'}
        elif identifier in ('net_revenue','marketplace_net') and fin_ok:
            value=fin_amount('revenue' if identifier=='net_revenue' else 'marketplace_net');refs=[bundle.ref('finance',basis)];checks={'source_complete':'passed','financial_reconciled':'passed'}
        elif identifier in ('commission','logistics','storage','acceptance','acquiring','penalties','other_withholdings') and fin_ok:
            category='deductions' if identifier=='other_withholdings' else identifier
            data=ledger.get('by_category',{})
            if filters.active():
                data={category:str(sum((number(ledger.get('by_sku',{}).get(s,{}).get('by_category',{}).get(category,'0')) for s in selected),Decimal(0)))}
                if number(ledger.get('unallocated',{}).get('by_category',{}).get(category,'0'))!=0:data={category:None}
            raw=data.get(category,'0');value=str(-number(raw)) if raw is not None else None
            refs=[bundle.ref('finance',basis)];checks={'source_complete':'passed','financial_reconciled':'passed'}
        elif identifier in ('financial_sales_units','financial_returns_units') and fin_ok and bundle.profit.get('trade_lines') is not None:
            lines=bundle.profit['trade_lines'];kind='sale' if identifier=='financial_sales_units' else 'return'
            if filters.active():lines=[r for r in lines if r['sku'] in selected]
            covered={r['sku'] for r in bundle.profit['trade_lines']}
            uncovered=any(number(r.get('revenue','0'))!=0 and sku not in covered for sku,r in bundle.profit.get('by_sku',{}).items())
            if not uncovered:value=str(sum(r['quantity'] for r in lines if r['kind']==kind))
            refs=[bundle.ref('finance',basis)];checks={'source_complete':'passed','financial_reconciled':'passed'}
        elif identifier in ('operating_profit','gross_profit','net_profit','profit_before_tax','sold_cogs','estimated_profit','estimated_tax_reserve','confirmed_taxes','external_expenses','recovered_return_cogs','margin_percent','allocated_sku_profit') and fin_ok:
            result=profit_value(bundle,spec,rows,filters)
            value=result['value'];refs=result['refs'];checks=result['checks'];missing=result['missing'];reason=result['reason']
            if value is None:status='needs_input'
        if value is None and not missing and spec['implementation']=='existing' and (not filters.active() or filter_complete):
            extra=extra_value(bundle,spec,rows,filters,orders_complete)
            value=extra['value'];refs=extra['refs'];checks=extra['checks'];reason=extra['reason'];as_of=extra['as_of'];precision=extra.get('precision','timestamp')
            if extra['day'] is not None:ctx=ctx.model_copy(update={'date_from':str(extra['day']),'date_to':str(extra['day'])})
        if value is not None:
            if filters.active():checks['filter_coverage_complete']='passed'
            status='estimated' if spec['kind'] in ('estimate','forecast') else 'confirmed'
            if identifier!='days_cover_observed':reason=None
        else:refs=[]
        metric=MetricValue(metric_id=identifier,value=value,status=status,context=ctx,source_refs=refs,checks=checks,reason=reason,missing_inputs=missing,as_of=as_of,as_of_precision=precision)
        metrics.append(metric)
    ev=evidence(bundle) if fin_ok else {'checks':{},'profit_ok':False}
    for row in rows:
        sku=row['sku'];ordered=hrows.get(sku,{})
        pnl=bundle.profit.get('by_sku',{}).get(sku,{})
        costs_ok=ev['checks'].get('costs_complete')=='passed'
        direct_ok=all(ev['checks'].get(k)=='passed' for k in ('costs_complete','return_recovery_complete','external_expenses_confirmed'))
        actual_shared=number(bundle.profit.get('shared',{}).get('profit_effect'))==Decimal(0)
        allocated=bundle.profit.get('forecast',{}).get('by_sku',{}).get(sku,{}) if ev.get('forecast_ok') else {}
        product_view.append(dict(forecast_profit=allocated.get('profit'),forecast_margin=allocated.get('margin_percent'),shared_load=allocated.get('shared_load'),allocation_sold_units=allocated.get('sold_units'),sku=sku,article=row.get('article'),name=row.get('name'),brand=row.get('brand'),
            ordered_units=ordered.get('ordered_units','0') if orders_complete else None,
            ordered_amount=ordered.get('ordered_rub','0') if orders_complete else None,
            net_revenue=str(number(bundle.profit.get('by_sku',{}).get(sku,{}).get('revenue','0'))) if fin_ok and number(ledger.get('unallocated',{}).get('by_category',{}).get('sales','0'))==0 else None,
            available=sum(r['available'] for r in bundle.stock.get('rows',[]) if r['sku']==sku and r['scheme']==('fbw' if market=='wb' else 'fbo')) if bundle.stock.get('quality',{}).get('primary_source_complete') and any(r['sku']==sku and r['scheme']==('fbw' if market=='wb' else 'fbo') for r in bundle.stock.get('rows',[])) else None,sold_cogs=pnl.get('sold_cogs') if costs_ok else None,
            contribution_before_tax_and_shared=pnl.get('contribution_before_tax_and_shared') if direct_ok else None,
            profit=pnl.get('profit_after_shared') if ev['profit_ok'] and actual_shared else None))
    return metrics,product_view


def assemble_dashboard(store,cabinets,start,end,components,filters,compare_previous):
    metrics=[];views={};created=datetime.now(timezone.utc).isoformat()
    previous_end=start-timedelta(days=1);previous_start=previous_end-(end-start)
    for market,cabinet in cabinets.items():
        frame={};bundles={}
        for period,a,b in [('current',start,end)]+([('previous',previous_start,previous_end)] if compare_previous else []):
            bundle=NativeBundle(store,market,cabinet,a,b,components,period)
            bundles[period]=bundle
            values,products=adapt_period(bundle,filters);metrics.extend(values)
            frame[period]=dict(metrics=[dict(id=r.metric_id,value=r.value,status=r.status,reason=r.reason,missing_inputs=r.missing_inputs,label=metric_definition(r.metric_id)['label'],unit=metric_definition(r.metric_id)['unit'],basis=r.context.date_basis,formula=metric_definition(r.metric_id)['formula'],sources=[v.model_dump(mode='json') for v in r.source_refs],comparable=metric_definition(r.metric_id)['aggregation']!='snapshot' and metric_definition(r.metric_id)['kind']!='forecast') for r in values],
                forecast=bundle.profit.get('forecast') if not filters.active() and evidence(bundle).get('forecast_ok') else None,products=products,matrix=product_matrix(bundle,products,filters),advertising=advertising_view(bundle) if not filters.active() else {'status':'unavailable','campaigns':[],'products':[],'days':[],'reason':'Кампании содержат общие расходы; откройте весь кабинет'},daily=bundle.profit.get('daily',{'status':'unavailable','days':[]}) if not filters.active() and bundle.finance_complete() else {'status':'unavailable','days':[],'reason':'Дневной отчёт доступен для всего сверенного кабинета'},questions=bundle.rnp.get('profit_questions',bundle.profit.get('questions',[]))+bundle.inventory.get('questions',[]),source_times=dict(orders=bundle.rnp.get('source_retrieved_at'),finance=bundle.finance.get('retrieved_at'),advertising=bundle.ad.get('retrieved_at'),stock=bundle.stock_observed_to()))
        all_products=adapt_period(bundles['current'],MetricFilters())[1] if filters.active() else frame['current']['products']
        frame['current']['inventory']=inventory_view(bundles['current'],all_products,{r['sku'] for r in frame['current']['products']})
        frame['current']['valuation']=dict(status='unavailable',reason='Оценка бизнеса доступна только для всего кабинета',scenarios=[]) if filters.active() else {**cached_view(bundles['current']),'stock_cost_candidate':stock_cost_candidate(bundles['current'])}
        thresholds,threshold_id=load_thresholds(store,market,cabinet)
        frame['current']['alerts']=analyze_alerts(bundles['current'],bundles.get('previous'),frame['current']['products'],thresholds)
        frame['current']['alerts']['threshold_snapshot_id']=threshold_id
        views[market]=dict(cabinet=cabinet,**frame)
    doc=DashboardData(date_from=str(start),date_to=str(end),created_at=created,cabinets=cabinets,metrics=metrics,filters=filters,
        comparison_period=PeriodWindow(date_from=str(previous_start),date_to=str(previous_end)) if compare_previous else None)
    return dict(status='saved_partial' if any(r.status in ('unavailable','needs_input','partial') for r in metrics) else 'saved',
        data=doc.model_dump(mode='json'),view=dict(markets=views,period={'date_from':str(start),'date_to':str(end)},created_at=created,filters=filters.model_dump()),components=components)
