"""Product × financial-day matrix. Period orders are never spread over days."""
from datetime import timedelta
from decimal import Decimal
from readonly_mcp.dashboard_profit import evidence
from readonly_mcp.profit_analysis import serialized
from readonly_mcp.daily_orders import checked_daily


def product_matrix(bundle,products,filters):
    dates=[];day=bundle.start
    while day<=bundle.end:dates.append(str(day));day+=timedelta(days=1)
    report=bundle.profit;daily=report.get('daily',{});checks=daily.get('reconciliation',{})
    valid=bundle.finance_complete() and all(checks.get(k,{}).get('matched') is True for k in ('revenue','marketplace_net'))
    ev=evidence(bundle) if valid else {'checks':{},'profit_ok':False}
    cost_ok=ev['checks'].get('costs_complete')=='passed'
    return_ok=ev['checks'].get('return_recovery_complete')=='passed'
    applications={r['line_id']:r for r in report.get('cost_applications',[])}
    inputs=report.get('period_inputs',{});recovery={r['line_id']:Decimal(r['amount']) for r in inputs.get('returns',[])}
    operations=bundle.finance.get('operations',[])
    no_common=not any(e.get('sku') is None and Decimal(e['signed_amount']) for op in operations for e in op['entries'])
    no_common=no_common and not any(r.get('sku') is None and Decimal(r['amount']) for k in ('expenses','taxes') for r in inputs.get(k,[]))
    dated_taxes=not any(not r.get('date') and Decimal(r['amount']) for r in inputs.get('taxes',[]))
    full_profit=valid and ev['profit_ok'] and no_common and dated_taxes
    histories=bundle.current_history();hrows=histories.get('rows',{})
    order_days=checked_daily(histories) if 'funnel' in bundle.records else {'status':'unavailable','rows':[]}
    orders_ok='funnel' in bundle.records and histories.get('complete') is True
    bridge=getattr(bundle,'rnp',{}).get('financial_bridge',{});bridge_summary=bridge.get('summary',{})
    ad_financial_known=valid and bridge_summary.get('financial_advertising_classification_complete') is True and bridge_summary.get('financial_source_reconciled') is True and bridge.get('snapshot_ids',{}).get('financial')==bundle.records.get('finance',({},))[0].get('id')
    rows=[];indexed={}
    for product in products:
        sku=product['sku'];values={d:dict(date=d,ordered_amount=None,ordered_units=None,revenue=Decimal(0) if valid else None,
            sold_units=0 if valid else None,returned_units=0 if valid else None,
            logistics=Decimal(0) if valid else None,commission=Decimal(0) if valid else None,
            advertising=Decimal(0) if ad_financial_known else None,sold_cogs=Decimal(0) if valid and cost_ok else None,
            recovered_cogs=Decimal(0) if valid and return_ok else None,marketplace_net=Decimal(0) if valid else None,
            external=Decimal(0),taxes=Decimal(0),profit=None,margin=None,spp_percent=None,order_price_before_spp=None,order_customer_price=None,average_order_unit_price=None,buyout_percent=None,forecast_units=None) for d in dates}
        indexed[sku]=values
        rows.append(dict(sku=sku,article=product.get('article'),name=product.get('name'),period={
            **product,'ordered_amount':hrows.get(sku,{}).get('ordered_rub','0') if orders_ok else None},days=list(values.values())))
    store_orders={d:dict(date=d,ordered_amount=Decimal(0),ordered_units=Decimal(0)) for d in dates}
    if order_days['status'] in ('matched','money_difference'):
        for values in indexed.values():
            for cell in values.values():cell.update(ordered_amount=Decimal(0),ordered_units=Decimal(0))
        for row in order_days['rows']:
            if row['sku'] not in indexed:continue
            for key in ('ordered_amount','ordered_units'):
                value=Decimal(row[key]);indexed[row['sku']][row['date']][key]=value;store_orders[row['date']][key]+=value
    prices=histories.get('order_prices',{}) if bundle.market=='wb' else {};price_rows={(r['sku'],r['date']):r for r in prices.get('days',[])} if prices.get('status')=='collected' else {}
    price_units=Decimal(0);order_units=Decimal(0)
    for sku,values in indexed.items():
        for day,cell in values.items():
            units=cell['ordered_units']
            if units is None or units<=0:continue
            order_units+=units;cell['average_order_unit_price']=cell['ordered_amount']/units
            price=price_rows.get((sku,day),{})
            if Decimal(str(price.get('price_sample_units',-1)))==units and all(price.get(k) is not None for k in ('spp_percent','order_price_before_spp','order_customer_price')):
                for key in ('spp_percent','order_price_before_spp','order_customer_price'):cell[key]=Decimal(price[key])
                price_units+=units
    if valid:
        for op in operations:
            for entry in op['entries']:
                if entry.get('sku') not in indexed:continue
                cell=indexed[entry['sku']][op['date']];value=Decimal(entry['signed_amount']);category=entry['category']
                cell['marketplace_net']+=value
                if category=='sales':cell['revenue']+=value
                if category in ('logistics','commission','advertising') and cell[category] is not None:cell[category]-=value
        for line in report.get('trade_lines',[]):
            if line['sku'] not in indexed:continue
            cell=indexed[line['sku']][line['ledger_date']]
            cell['sold_units' if line['kind']=='sale' else 'returned_units']+=line['quantity']
            if line['kind']=='sale' and cost_ok:
                app=applications[line['line_id']];cell['sold_cogs']+=Decimal(app['unit_cost'])*line['quantity']
            if line['kind']=='return' and return_ok:cell['recovered_cogs']+=recovery[line['line_id']]
        if full_profit:
            for kind,field in [('expenses','external'),('taxes','taxes')]:
                for row in inputs.get(kind,[]):
                    if row.get('sku') in indexed and row.get('date'):indexed[row['sku']][row['date']][field]+=Decimal(row['amount'])
            for values in indexed.values():
                for cell in values.values():
                    cell['profit']=cell['marketplace_net']-cell['sold_cogs']+cell['recovered_cogs']-cell['external']-cell['taxes']
                    if cell['revenue']>0:cell['margin']=cell['profit']/cell['revenue']*100
    for row in rows:
        for field in ('revenue','sold_units','returned_units','logistics','commission','advertising','sold_cogs','profit'):
            values=[cell[field] for cell in row['days']]
            row['period'][field]=sum((Decimal(str(v)) for v in values),Decimal(0)) if all(v is not None for v in values) else None
        row['period']['ordered_units']=hrows.get(row['sku'],{}).get('ordered_units') if orders_ok else None
        row['period']['margin']=row['period']['profit']/row['period']['revenue']*100 if row['period']['profit'] is not None and row['period']['revenue'] is not None and row['period']['revenue']>0 else None
        active=[d for d in row['days'] if d['ordered_units'] is not None and d['ordered_units']>0]
        for field in ('spp_percent','order_price_before_spp','order_customer_price','average_order_unit_price'):
            row['period'][field]=sum((d[field]*d['ordered_units'] for d in active),Decimal(0))/sum((d['ordered_units'] for d in active),Decimal(0)) if active and all(d[field] is not None for d in active) else None
        qty=row['period']['ordered_units'];cash=row['period'].get('ordered_amount')
        row['period']['average_order_unit_price']=Decimal(cash)/Decimal(qty) if qty is not None and Decimal(qty)>0 and cash is not None else None
    stock_rows=[]
    if bundle.stock.get('quality',{}).get('primary_source_complete'):
        selected={r['sku'] for r in products}
        stock_rows=[{k:r.get(k) for k in ('sku','scheme','warehouse_id','warehouse_name','available','reserved','variant_id')} for r in bundle.stock.get('rows',[]) if r['sku'] in selected]
    return serialized(dict(dates=dates,products=rows,store_days=daily.get('days',[]) if valid and not filters.active() else [],
        order_days=list(store_orders.values()) if order_days['status'] in ('matched','money_difference') else [],order_days_status=order_days['status'],order_days_reconciliation={k:v for k,v in order_days.items() if k!='rows'},order_date_basis='order_date',order_days_retrieved_at=histories.get('daily_retrieved_at') or getattr(bundle,'rnp',{}).get('source_retrieved_at'),
        price_coverage=dict(source_status=prices.get('status','not_collected'),matched_units=price_units,ordered_units=order_units,method='/api/v1/supplier/orders',retrieved_at=prices.get('retrieved_at'),note='Сверены количества SKU/день, не идентичность заказов по srid. Оперативные цены не используются для финансовой прибыли.') if bundle.market=='wb' else None,
        financial_days_verified=valid,date_basis='rrDate' if bundle.market=='wb' else 'accrual_date',
        source_snapshot_ids={k:v[0]['id'] for k,v in bundle.records.items()},stock_positions=stock_rows,
        stock_observed_at=bundle.stock_observed_to(),stock_errors=bundle.stock.get('quality',{}).get('errors',[]),
        note=('Заказы по дням сверены с итогом периода. ' if order_days['status']=='matched' else 'Количество заказов по дням сходится, суммы имеют явное расхождение с периодным отчётом: '+order_days.get('amount_delta','')+' ₽; абсолютные расхождения SKU: '+order_days.get('amount_absolute_delta','')+' ₽. Значения не подгоняются. ' if order_days['status']=='money_difference' else 'Дневные заказы не прошли сверку или ещё не загружены. ')+
        'Заказы — по дате заказа; финансы — по дате признания. СПП и прогноз не распределяются из итогов периода.'))
