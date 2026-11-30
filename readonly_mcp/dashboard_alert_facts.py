"""Extract alert evidence only from exact, scoped native bundles."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from readonly_mcp.dashboard_alerts import ratio, evaluate_product
from readonly_mcp.dashboard_profit import evidence
from readonly_mcp.marketplace_time import parse_timestamp


def amount(value):
    if value is None:return None
    value=Decimal(str(value))
    return value if value.is_finite() else None


def financial_facts(bundle, sku):
    if not bundle or not bundle.finance_complete():return {}
    ledger=bundle.finance['summary']; item=ledger.get('by_sku',{}).get(sku)
    if item is None:return {}  # No unverified zero baseline for an absent SKU.
    cats=item['by_category'];revenue=amount(cats.get('sales','0'))
    lines=[r for r in bundle.profit.get('trade_lines',[]) if r['sku']==sku]
    units=sum(r['quantity'] for r in lines if r['kind']=='sale') if lines else None
    return dict(revenue=revenue,sold_units=Decimal(units) if units is not None else None,
        logistics=-amount(cats.get('logistics','0')),deductions=-amount(cats.get('deductions','0')),
        commission_share=ratio(-amount(cats.get('commission','0')),revenue))


def product_facts(bundle, previous, sku, article, thresholds, now=None):
    f=financial_facts(bundle,sku);past=financial_facts(previous,sku)
    f.update(sku=sku,article=article,period={'date_from':str(bundle.start),'date_to':str(bundle.end)},
        previous_sold_units=past.get('sold_units'),previous_commission_share=past.get('commission_share'),
        previous_deductions=past.get('deductions'),sources={name:{'snapshot_id':r[0]['id'],
        'date_from':r[1].get('date_from'),'date_to':r[1].get('date_to')} for name,r in bundle.records.items()})
    if previous:
        f['previous_period']={'date_from':str(previous.start),'date_to':str(previous.end)}
        f['sources']['previous_finance']={'snapshot_id':previous.records['finance'][0]['id']} if 'finance' in previous.records else None
    if bundle.finance_complete():
        ev=evidence(bundle);shared=amount(bundle.profit.get('shared',{}).get('profit_effect'))
        f['profit']=amount(bundle.profit.get('by_sku',{}).get(sku,{}).get('profit_after_shared')) if ev['profit_ok'] and shared==0 else None
    history=bundle.current_history()
    if 'funnel' in bundle.records and history.get('complete') is True:
        row=history.get('rows',{}).get(sku)
        if row:
            f['orders']=amount(row.get('ordered_units'));f['ordered_amount']=amount(row.get('ordered_rub'))
    ad=bundle.ad;summary=ad.get('summary',{})
    if 'ad_raw' in bundle.records and all(summary.get(k) is True for k in ('control_complete','control_reconciliation_complete','allocation_complete')):
        row=next((r for r in ad.get('products',[]) if r['sku']==sku),{})
        f['ad_expense']=amount(row.get('expense_rub'))
    cohort=next((r.get('funnel',{}) for r in bundle.rnp.get('products',[]) if r['sku']==sku),{})
    if 'funnel' in bundle.records and bundle.rnp.get('quality',{}).get('cohort_status') in ('native_order_cohort','exact_posting_sku_join_with_analytics_quantity_check') and cohort.get('cohort_consistent'):
        bought=amount(cohort.get('cohort_buyouts'));cancelled=amount(cohort.get('cohort_cancellations'));orders=amount(cohort.get('ordered_units'))
        if bought is not None and cancelled is not None:
            f.update(resolved_buyouts=bought,resolved_orders=bought+cancelled,cohort_resolution_percent=ratio(bought+cancelled,orders))
    primary='fbw' if bundle.market=='wb' else 'fbo'
    positions=[r for r in bundle.stock.get('rows',[]) if r['sku']==sku and r['scheme']==primary]
    stamp=bundle.stock_observed_to();f['stock_observed_at']=stamp
    if positions and bundle.stock.get('quality',{}).get('primary_source_complete') and stamp:
        now=now or datetime.now(timezone.utc)
        try:observed=parse_timestamp(stamp)
        except (ValueError,TypeError):
            f['stock_reason']='Некорректное время снимка остатков'
            return f
        f['stock_reason']='Остатки устарели, из будущего или не соответствуют окну спроса'
        observed_day=observed.astimezone(timezone(timedelta(hours=3))).date()
        fresh=timedelta(0)<=now-observed<=timedelta(hours=thresholds.max_stock_age_hours) and observed_day>bundle.end
        if fresh and (f.get('orders') is None or f['orders']<thresholds.min_sample_units):
            f['stock_reason']='Недостаточно наблюдаемых заказов для оценки покрытия запасов'
        if fresh and f.get('orders') is not None and f['orders']>=thresholds.min_sample_units:
            available=sum(r['available'] for r in positions)
            f['stock_available']=Decimal(available)
            f['stock_estimate_days']=Decimal(available)*(bundle.end-bundle.start+timedelta(days=1)).days/f['orders']
    return f


def analyze_alerts(bundle, previous, products, thresholds, now=None):
    # Comparison is only allowed across adjacent equal windows of the same cabinet.
    if previous and (previous.market!=bundle.market or previous.cabinet!=bundle.cabinet or
        previous.end!=bundle.start-timedelta(days=1) or previous.end-previous.start!=bundle.end-bundle.start):previous=None
    evaluations=[]
    for row in products:
        facts=product_facts(bundle,previous,row['sku'],row.get('article'),thresholds,now)
        result=evaluate_product(facts,thresholds)
        for r in result:
            r['evidence'].update(previous_period=facts.get('previous_period') if r['rule'] in ('sales_decline','fee_change') else None,
                stock_observed_at=facts.get('stock_observed_at') if r['rule']=='low_stock' else None)
        evaluations.extend(result)
    priorities=['negative_profit','low_margin','high_drr','high_logistics','fee_change','sales_decline','low_buyout','low_stock']
    signals=sorted((r for r in evaluations if r['status']=='triggered'),key=lambda r:(priorities.index(r['rule']),r['sku']));gaps={}
    for r in evaluations:
        if r['status']=='unknown':
            group=gaps.setdefault((r['rule'],r['reason']),dict(rule=r['rule'],title=r['title'],reason=r['reason'],skus=[]))
            group['skus'].append(r['sku'])
    return dict(policy_version='product_alerts_v1',thresholds=thresholds.model_dump(mode='json'),
        default_policy_notice='Пороги — настройки аналитических правил, не универсальные нормативы.',
        signals=signals,gaps=list(gaps.values()),counts=dict(triggered=len(signals),unknown=sum(r['status']=='unknown' for r in evaluations),clear=sum(r['status']=='clear' for r in evaluations)),
        evaluated_products=len(products),scope='Точная выборка кабинета; общие расходы не распределяются',
        checked_at=(now or datetime.now(timezone.utc)).isoformat())
