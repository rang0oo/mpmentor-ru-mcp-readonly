"""Inventory arithmetic. Current stock is not a historical stock-out observation."""
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal,ROUND_CEILING
from readonly_mcp.ozon_identity import identifier
from readonly_mcp.business_analysis import abc_analysis


def quantity(value):
    n=Decimal(str(value))
    if not n.is_finite() or n<0 or n!=n.to_integral_value():raise ValueError('Invalid stock quantity')
    return int(n)


def normalize_wb(items):
    result=[];seen=set()
    for row in items:
        sku=identifier(row['nmId']);key=(sku,identifier(row['chrtId']),str(row['warehouseId']))
        if key in seen:raise ValueError('Duplicate WB stock location')
        seen.add(key)
        result.append(dict(sku=sku,scheme='fbw',warehouse_id=key[2],variant_id=key[1],warehouse_name=row.get('warehouseName'),
            available=quantity(row['quantity']),reserved=None,present=None,incoming_supply=None,
            to_customer=quantity(row['inWayToClient']),from_customer=quantity(row['inWayFromClient'])))
    return result


def normalize_ozon(items):
    result=[];seen=set()
    for item in items:
        for row in item['stocks']:
            sku=identifier(row['sku']);scheme=row['type']
            key=(sku,scheme,row.get('shipment_type','SHIPMENT_TYPE_GENERAL'))
            if key[:2] in seen or scheme not in ('fbo','fbs','rfbs'):raise ValueError('Duplicate or unknown Ozon stock scheme')
            seen.add(key[:2]);present=quantity(row['present']);reserved=quantity(row['reserved'])
            if reserved>present:raise ValueError('Ozon reserved exceeds present')
            result.append(dict(sku=sku,article=item['offer_id'],scheme=scheme,shipment_type=key[2],
                available=present-reserved,reserved=reserved,present=present,incoming_supply=None,
                to_customer=None,from_customer=None))
    return result


def recommend(available,settings,observed_on,*,eligible):
    result=dict(recommended_units=None,missing_inputs=[],kind='planning_estimate',reason=None)
    if not eligible:return {**result,'reason':'discounted_or_unverified_identity'}
    fields=('daily_demand','lead_days','review_days','safety_days','pack_size')
    missing=[k for k in fields if settings.get(k) is None]
    if available is None:missing.append('available_stock')
    if settings.get('incoming_complete') is not True:missing.append('incoming_complete')
    if settings.get('incoming') is None:missing.append('incoming')
    if missing:return {**result,'missing_inputs':missing}
    speed=Decimal(str(settings['daily_demand']))
    if not speed.is_finite() or speed<0:raise ValueError('Invalid daily demand')
    lead,review,safety,pack=[quantity(settings[k]) for k in fields[1:]]
    if not pack or not review:raise ValueError('Pack size and review days must be positive')
    available=quantity(available);horizon=lead+review+safety;target=observed_on+timedelta(days=horizon)
    incoming=[];seen=set()
    for row in settings.get('incoming',[]):
        arrival=date.fromisoformat(row['arrival_date']);units=quantity(row['units'])
        if not row['id'] or row['id'] in seen:raise ValueError('Duplicate or empty incoming shipment ID')
        seen.add(row['id'])
        if arrival<observed_on:return {**result,'missing_inputs':['overdue_incoming']}
        if arrival<=target:incoming.append((arrival,units))
    amount=sum(u for _,u in incoming)
    units=max(Decimal(0),speed*horizon-available-amount)
    # Evaluate shortage at every scheduled arrival and before our new shipment can arrive.
    balance=Decimal(available);last=observed_on;shortage=False;eta=observed_on+timedelta(days=lead)
    for arrival,n in sorted(incoming)+[(eta,0)]:
        if arrival>eta:continue
        balance-=speed*(arrival-last).days;shortage=shortage or balance<0
        balance+=n;last=arrival
    return dict(**{k:v for k,v in result.items() if k not in ('recommended_units','reason')},
        reason='explicit_user_demand',recommended_units=int((units/pack).to_integral_value(rounding=ROUND_CEILING))*pack,
        incoming_counted_units=amount,target_date=str(target),stockout_before_arrival=shortage,
        daily_demand=str(speed),days_cover=str(Decimal(available)/speed) if speed else None,
        warning='План по подтверждённому спросу; не моделирует акции и сезонность. Товары в пути без даты не вычтены.')


def inventory_report(market,cabinet,start,end,rnp,source,planning):
    """Whole-cabinet ABC and separate current warehouse positions. No imputed history."""
    days=(end-start).days+1
    if not 1<=days<=365:raise ValueError('Invalid inventory analysis period')
    primary='fbw' if market=='wb' else 'fbo';stocks={};products=[];questions=[]
    for row in source['rows']:stocks.setdefault(row['sku'],[]).append(row)
    native={r['sku']:r for r in rnp['products']}
    for sku in sorted(native.keys()|stocks.keys()):
        row=native.get(sku,{});positions=stocks.get(sku,[]);current=[r for r in positions if r['scheme']==primary]
        available=sum(r['available'] for r in current) if current else None
        ordered=row.get('funnel',{}).get('ordered_units');cash=row.get('funnel',{}).get('ordered_rub')
        speed=Decimal(str(ordered))/days if ordered is not None else None
        identity=row.get('identity',{});eligible=market=='wb' or (identity.get('status')=='confirmed' and identity.get('kind')=='standard')
        observed=datetime.fromisoformat(source['observed_to'].replace('Z','+00:00')).astimezone(timezone(timedelta(hours=3))).date();plan=recommend(available,planning.get(sku,{}),observed,eligible=eligible)
        if eligible and plan['missing_inputs'] and ((available or 0)>0 or Decimal(str(ordered or '0'))>0 or sku in planning):
            questions.append(dict(sku=sku,scheme=primary,missing_inputs=plan['missing_inputs'],
                question='Укажите дневной спрос без дней отсутствия, срок поставки, период пересмотра, страховой запас в днях, кратность упаковки и подтверждённые приходы с датами; подтвердите полноту списка приходов, в том числе пустого.'))
        pnl=row.get('profit') or {}
        products.append(dict(sku=sku,article=row.get('article') or next((r.get('article') for r in positions if r.get('article')),None),
            name=row.get('name'),identity=identity,stocks=positions,primary_scheme=primary,available_primary=available,
            ordered_units=ordered,ordered_rub=cash,calendar_daily_orders=str(speed) if speed is not None else None,
            availability_adjusted_daily_demand=None,average_stock_units=None,inventory_turnover_days=None,
            days_cover_at_observed_speed=str(Decimal(available)/speed) if available is not None and speed is not None and speed>0 else None,
            stock_observed_on=str(observed),financial_net_sales_rub=pnl.get('revenue', '0' if rnp.get('inventory_financial_coverage_complete') and not pnl else None),profit_rub=pnl.get('profit_after_shared') if rnp.get('inventory_profit_identity_valid',True) else None,plan=plan,
            stock_risk='unavailable' if available is None else ('no_stock' if available==0 else ('no_observed_orders' if speed==0 else 'observed_speed_only'))))
    # Require complete bases; partial rankings must not masquerade as whole-cabinet ABC.
    revenue_status='available' if products and all(r['financial_net_sales_rub'] is not None for r in products) else 'unavailable_incomplete_revenue'
    profit_status='available' if products and all(r['profit_rub'] is not None for r in products) else 'unavailable_incomplete_profit'
    for field,value,status in [('abc_revenue','financial_net_sales_rub',revenue_status),('abc_profit','profit_rub',profit_status)]:
        ranked=abc_analysis([dict(sku=r['sku'],value=r[value]) for r in products]) if status=='available' else []
        ranks={r['sku']:r for r in ranked}
        for row in products:row[field]=ranks.get(row['sku'])
    return dict(status='saved_partial' if source.get('quality',{}).get('errors') or revenue_status!='available' or profit_status!='available' or questions else 'saved',
        market=market,cabinet=cabinet,date_from=str(start),date_to=str(end),products=products,questions=questions,
        source_rnp_snapshot_id=rnp.get('snapshot_id'),stock_observed_from=source['observed_from'],stock_observed_to=source['observed_to'],
        abc_revenue_status=revenue_status,abc_profit_status=profit_status,
        scope='all source SKUs before display filters; schemes never combined',quality=source.get('quality',{}),
        warnings=['Текущий снимок запасов не является историей наличия за период.',
            'Дни запаса по календарной скорости — оценка; потерянный спрос из-за отсутствия неизвестен.',
            'Приходы, возвраты и перемещения не равны свободному остатку. Даты будущих приходов подтверждает пользователь.',
            'Уценка не увеличивает спрос и запас исходного комплекта. Финансовые и заказные даты разделены.',
            'ABC по прибыли недоступен без полной прибыли; прогнозная прибыль не заменяет её.'])
