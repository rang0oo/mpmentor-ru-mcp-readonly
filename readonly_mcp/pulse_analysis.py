"""Order-date funnel and explicitly retrospective forecast validation."""
from datetime import date,timedelta
from decimal import Decimal
from readonly_mcp.expense_ledger import number,ZERO
from readonly_mcp.rnp_economics import percent
from readonly_mcp.profit_analysis import serialized

FIELDS=('ordered_units','ordered_rub','opens','carts','search_views','cohort_buyouts','cohort_cancellations')


def item(period,sku):
    if not period.get('complete'):return {k:None for k in FIELDS}
    row=period['rows'].get(sku)
    if row is not None:return {**row,**{k:None if row.get(k) is None else number(row[k]) for k in FIELDS}}
    # Absence only confirms zero events in a completely enumerated, unfiltered period.
    result={k:(ZERO if k in ('ordered_units','ordered_rub') or any(r.get(k) is not None for r in period['rows'].values()) else None) for k in FIELDS}
    result['cohort_complete']=period.get('cohort_basis')=='order_date'
    return result


def funnel(row):
    values={k:row.get(k) for k in FIELDS};ordered=values['ordered_units'];buyouts=values['cohort_buyouts'];cancel=values['cohort_cancellations']
    known=ordered is not None and buyouts is not None and cancel is not None
    valid=known and buyouts+cancel<=ordered
    pending=ordered-buyouts-cancel if valid else None
    return dict(**values,pending_units=pending,cohort_consistent=bool(valid),
        open_to_cart_percent=percent(values['carts'],values['opens']),
        cart_to_order_percent=percent(ordered,values['carts']),open_to_order_percent=percent(ordered,values['opens']),
        buyout_share_of_orders_percent=percent(buyouts,ordered) if valid else None,
        buyout_resolved_percent=percent(buyouts,buyouts+cancel) if valid else None,
        cohort_resolution_percent=percent(buyouts+cancel,ordered) if valid else None,
        warning='Конверсии событий/единиц, не вероятность уникального посетителя. Доля выкупов среди решённых заказов не равна доле среди всех заказов.')


def mature_rate(periods,sku,origin,maturity_days):
    bought=ZERO;cancelled=ZERO;pending=ZERO;selected=[]
    cutoff=origin-timedelta(days=maturity_days)
    for period in periods:
        if date.fromisoformat(period['date_to'])>cutoff:continue
        row=item(period,sku);state=funnel(row)
        if not row.get('cohort_complete') or not state['cohort_consistent']:continue
        ordered=row['ordered_units'];resolved=row['cohort_buyouts']+row['cohort_cancellations']
        if not ordered or resolved/ordered<Decimal('.98'):continue
        bought+=row['cohort_buyouts'];cancelled+=row['cohort_cancellations'];pending+=state['pending_units']
        selected.append(dict(date_from=period['date_from'],date_to=period['date_to']))
    resolved=bought+cancelled
    return (bought/resolved if resolved>=20 else None),dict(resolved_units=str(resolved),pending_units=str(pending),
        periods=selected,maturity_days=maturity_days,minimum_resolved_units=20,minimum_resolution_percent=98,
        status='eligible' if resolved>=20 else 'insufficient_mature_cohorts')


def mean(values):return sum(values,ZERO)/len(values) if values and all(v is not None for v in values) else None


def analyze_history(periods,observed_on,*,maturity_days=28):
    if len(periods)<2:raise ValueError('Current and previous periods are required')
    for index,period in enumerate(periods):
        a=date.fromisoformat(period['date_from']);b=date.fromisoformat(period['date_to'])
        if a>b:raise ValueError('Invalid pulse history period')
        if index and b!=date.fromisoformat(periods[index-1]['date_from'])-timedelta(days=1):raise ValueError('Pulse history has gap or overlap')
        if b-a!=date.fromisoformat(periods[0]['date_to'])-date.fromisoformat(periods[0]['date_from']):raise ValueError('Forecast periods must have equal length')
    products={};skus=set().union(*(p['rows'].keys() for p in periods))
    absolute=ZERO;naive_absolute=ZERO;actual_sum=ZERO;tested=0;buyout_absolute=ZERO;buyout_actual=ZERO;buyout_tested=0
    duration=date.fromisoformat(periods[0]['date_to'])-date.fromisoformat(periods[0]['date_from'])+timedelta(days=1)
    forecast_start=max(date.fromisoformat(periods[0]['date_to'])+timedelta(days=1),observed_on)
    for sku in sorted(skus):
        rows=[item(p,sku) for p in periods];current=funnel(rows[0]);previous=funnel(rows[1])
        prediction=mean([r['ordered_units'] for r in rows[:4]]) if len(rows)>=4 else None
        cash=mean([r['ordered_rub'] for r in rows[:4]]) if len(rows)>=4 else None
        origin=forecast_start-timedelta(days=1);rate,evidence=mature_rate(periods,sku,origin,maturity_days)
        expected_current=None
        if rate is not None and current['cohort_consistent']:
            expected_current=rows[0]['cohort_buyouts']+current['pending_units']*rate
        holdout=mean([r['ordered_units'] for r in rows[1:5]]) if len(rows)>=5 else None
        actual=rows[0]['ordered_units'];naive=rows[1]['ordered_units']
        if holdout is not None and actual is not None and naive is not None and (holdout or actual or naive):
            absolute+=abs(holdout-actual);naive_absolute+=abs(naive-actual);actual_sum+=actual;tested+=1
        buyout_check=dict(status='insufficient_mature_history',prediction_units=None,actual_units=None)
        for i,period in enumerate(periods):
            if date.fromisoformat(period['date_to'])>observed_on-timedelta(days=maturity_days):continue
            state=funnel(rows[i])
            if not rows[i].get('cohort_complete') or not state['cohort_consistent'] or state['pending_units']!=0 or not rows[i]['ordered_units']:continue
            prior_rate,prior_evidence=mature_rate(periods[i+1:],sku,date.fromisoformat(period['date_from'])-timedelta(days=1),maturity_days)
            if prior_rate is None:continue
            predicted=rows[i]['ordered_units']*prior_rate;actual_buyout=rows[i]['cohort_buyouts']
            buyout_absolute+=abs(predicted-actual_buyout);buyout_actual+=actual_buyout;buyout_tested+=1
            buyout_check=dict(status='retrospective_holdout',date_from=period['date_from'],date_to=period['date_to'],
                prediction_units=str(predicted),actual_units=str(actual_buyout),training_cohorts=prior_evidence)
            break
        products[sku]=dict(sku=sku,funnel=current,previous=previous,
            change_ordered_rub_percent=percent(rows[0]['ordered_rub']-rows[1]['ordered_rub'],rows[1]['ordered_rub']) if rows[0]['ordered_rub'] is not None and rows[1]['ordered_rub'] is not None else None,
            forecast=dict(kind='forecast',model='mean_4_completed_periods',date_from=str(forecast_start),date_to=str(forecast_start+duration-timedelta(days=1)),
                ordered_units=prediction,ordered_rub=cash,buyout_units=prediction*rate if prediction is not None and rate is not None else None,
                buyout_rub_at_order_prices=cash*rate if cash is not None and rate is not None else None,
                current_cohort_expected_buyouts=expected_current,
                current_cohort_expected_rub_at_order_prices=expected_current*rows[0]['ordered_rub']/rows[0]['ordered_units'] if expected_current is not None and rows[0]['ordered_units'] else (ZERO if rows[0]['ordered_units']==0 else None),mature_buyout_percent=percent(rate,Decimal(1)),
                calibration=evidence,training_units=[r['ordered_units'] for r in rows[:4]],training_through=periods[0]['date_to'],data_gap_days=(forecast_start-date.fromisoformat(periods[0]['date_to'])).days-1),
            backtest=dict(prediction_units=holdout,actual_units=actual,absolute_error_units=abs(holdout-actual) if holdout is not None and actual is not None else None,
                naive_previous_period_units=naive,training_periods=[dict(date_from=p['date_from'],date_to=p['date_to']) for p in periods[1:5]],buyouts=buyout_check))
    totals={k:sum((p['funnel'][k] for p in products.values()),ZERO) if all(p['funnel'][k] is not None for p in products.values()) else None for k in FIELDS}
    if not products:
        for field in FIELDS:
            if field not in ('ordered_units','ordered_rub') and (periods[0].get('cohort_basis')!='order_date' or field=='search_views'):totals[field]=None
    complete_forecast=all(p['forecast']['ordered_units'] is not None for p in products.values())
    summary=funnel(totals)
    current_cash=[p['forecast']['current_cohort_expected_rub_at_order_prices'] for p in products.values()]
    summary['current_cohort_expected_rub_at_order_prices']=sum(current_cash,ZERO) if all(v is not None for v in current_cash) else None
    summary['forecast_ordered_units']=sum((p['forecast']['ordered_units'] for p in products.values()),ZERO) if complete_forecast else None
    return serialized(dict(products=products,summary=summary,backtest=dict(status='retrospective_holdout' if tested else 'insufficient_history',
        product_count=tested,wape_percent=percent(absolute,actual_sum),mae_units=absolute/tested if tested else None,
        naive_wape_percent=percent(naive_absolute,actual_sum),beats_previous_period=absolute<naive_absolute if tested else None,
        buyout_product_count=buyout_tested,buyout_wape_percent=percent(buyout_absolute,buyout_actual),
        warning='Ретроспективная проверка актуальной версии истории, не симуляция данных, доступных тогда. Целевой период исключён из обучения. Показывает ошибку, не обещает точность.'),
        forecast_warning='Модель наблюдаемых заказов; не восстанавливает спрос в дни отсутствия товара и не знает будущих акций/цен. Прогноз и зрелость когорт — явные предположения, не окончательные продажи.'))


def compose_pulse(context,source,advertising,profit,observed_on,*,maturity_days=28):
    if source['periods'][0]['date_from']!=context['date_from'] or source['periods'][0]['date_to']!=context['date_to']:
        raise ValueError('RNP funnel context mismatch')
    for component in (advertising,profit):
        if component.get('context') and any(component['context'].get(k)!=context[k] for k in ('market','cabinet','date_from','date_to','currency')):
            raise ValueError('RNP component context mismatch')
    history=analyze_history(source['periods'],observed_on,maturity_days=maturity_days)
    ad_rows={r['sku']:r for r in advertising.get('products',[])};profit_rows=profit.get('by_sku',{})
    skus=history['products'].keys()|ad_rows.keys()|profit_rows.keys();products=[];financial_units={}
    for line in profit.get('trade_lines',[]):
        target=financial_units.setdefault(line['sku'],dict(buyouts=0,returns=0))
        target['buyouts' if line['kind']=='sale' else 'returns']+=line['quantity']
    ad_summary=advertising.get('summary',{});expense=ad_summary.get('expense_rub')
    for sku in sorted(skus):
        row=history['products'].get(sku,dict(sku=sku,funnel=funnel(item(source['periods'][0],sku)),forecast={},backtest={}))
        native=next((p['rows'][sku] for p in source['periods'] if sku in p['rows']),{})
        ad=ad_rows.get(sku,{});pnl=profit_rows.get(sku)
        direct=ad.get('direct_expense_rub');full=ad.get('expense_rub');base=row['funnel']['ordered_rub']
        # Absence only confirms no direct spend when the complete source allocation proves it.
        if not ad and ad_summary.get('allocation_complete'):direct=full='0'
        products.append(dict(**row,article=native.get('article') or source.get('product_articles',{}).get(sku),name=native.get('name'),
            financial_units=financial_units.get(sku,dict(buyouts=0,returns=0)) if profit.get('trade_lines') is not None else None,
            financial_date_basis='rrDate' if context['market']=='wb' else 'accrual_date',
            profit=pnl,advertising=dict(expense_rub=full,direct_expense_rub=direct,
                drr_in_orders_percent=percent(number(full) if full is not None else None,number(base) if base is not None else None),
                drr_direct_in_orders_percent=percent(number(direct) if direct is not None else None,number(base) if base is not None else None),
                drr_in_net_sales_percent=percent(number(full) if full is not None else None,number(pnl['revenue']) if pnl and pnl.get('revenue') is not None else None),
                drr_in_forecast_order_prices_percent=percent(number(full) if full is not None else None,number(row['forecast']['current_cohort_expected_rub_at_order_prices']) if row['forecast'].get('current_cohort_expected_rub_at_order_prices') is not None else None),
                metrics_by_scope=ad.get('metrics_by_scope',{})),organic_ordered_units=None))
    products.sort(key=lambda r:(-number(r['funnel']['ordered_rub'] or '0'),r['sku']))
    summary=dict(**history['summary'],
        financial_buyouts=sum(r['buyouts'] for r in financial_units.values()) if profit.get('trade_lines') is not None else None,
        financial_returns=sum(r['returns'] for r in financial_units.values()) if profit.get('trade_lines') is not None else None,
        financial_net_sales_rub=profit.get('summary',{}).get('revenue'),financial_marketplace_net=profit.get('summary',{}).get('marketplace_net'),
        profit=profit.get('summary',{}).get('profit'),
        estimated_profit=profit.get('summary',{}).get('estimated_profit'),advertising_rub=expense,
        drr_in_orders_percent=percent(number(expense) if expense is not None else None,number(history['summary']['ordered_rub']) if history['summary']['ordered_rub'] is not None else None))
    summary['drr_in_forecast_order_prices_percent']=percent(number(expense) if expense is not None else None,number(summary['current_cohort_expected_rub_at_order_prices']) if summary['current_cohort_expected_rub_at_order_prices'] is not None else None)
    quality=dict(funnel_status=source.get('funnel_status','unknown'),cohort_status=source.get('cohort_status','unknown'),
        advertising_reconciled=ad_summary.get('control_reconciliation_complete',False),advertising_allocation_complete=ad_summary.get('allocation_complete',False),
        advertising_detail_reconciled=ad_summary.get('sku_detail_reconciliation_complete',ad_summary.get('allocation_complete',False)),
        advertising_component_difference_absolute_rub=ad_summary.get('reported_component_difference_absolute_rub'),
        advertising_hierarchy_difference_count=ad_summary.get('source_hierarchy_difference_count',0),
        profit_status=profit.get('status','not_saved'),history_complete=source.get('history_complete',True),
        organic_attribution='not_identifiable_from_overlapping_ad_reports',
        cohort_error=source.get('cohort_error'),funnel_error=source.get('funnel_error'),cohort_observed_through=source.get('cohort_observed_through'),
        buyout_forecast_products=sum(r['forecast'].get('buyout_units') is not None for r in products),
        forecast_products_with_order_activity=sum(number(r['funnel']['ordered_units'] or '0')>0 for r in products))
    quality['cohorts_complete_for_ordered_products']=all(number(r['funnel']['ordered_units'] or '0')==0 or r['funnel']['cohort_consistent'] for r in products)
    quality['order_forecast_validated']=history['backtest']['status']=='retrospective_holdout' and history['summary']['forecast_ordered_units'] is not None
    return dict(context=context,products=products,summary=summary,quality=quality,backtest=history['backtest'],
        advertising_summary=ad_summary,profit_questions=profit.get('questions',[]),shared_profit=profit.get('shared'),
        shared_advertising_rub=ad_summary.get('confirmed_shared_expense_rub'),
        unallocated_advertising_rub=ad_summary.get('unallocated_expense_rub'),
        advertising_component_difference_rub=ad_summary.get('reported_component_difference_rub'),
        forecast_warning=history['forecast_warning'],
        organic_warning='Атрибутированные заказы рекламы могут пересекаться между инструментами. Их вычитание из всех заказов не доказывает число органических заказов.',
        date_bases=dict(funnel='order_date WB; native analytics date Ozon',financial='rrDate WB; accrual_date Ozon',
            advertising='source advertising statistics dates; attribution windows may differ',forecast='future expectation, not realized sales'))
