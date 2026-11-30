"""Ozon cohort identity: exact posting_number + SKU, never calendar sales/order ratios."""
from datetime import datetime,time,timezone,timedelta
from readonly_mcp.marketplace_time import parse_timestamp
from readonly_mcp.expense_ledger import number,money,ZERO

MSK=timezone(timedelta(hours=3))


async def fetch_postings(request,operation,start,end):
    cursor='';seen=set();ids=set();rows=[]
    for _ in range(200):
        data=await request(operation,dict(filter=dict(since=datetime.combine(start,time.min,MSK).isoformat(),
            to=datetime.combine(end,time.max,MSK).isoformat()),limit=100,cursor=cursor,sort_dir='ASC',
            **{'with':dict(analytics_data=False,financial_data=False)}))
        batch=data['postings'];following=data['cursor'];more=data['has_next']
        if not isinstance(batch,list) or not isinstance(following,str) or type(more) is not bool:raise ValueError('Invalid posting cursor page')
        for raw in batch:
            identifier=raw['posting_number']
            if identifier in ids:raise ValueError('Duplicate posting identity')
            ids.add(identifier)
            field='created_at' if operation=='ozon_fbo_list' else 'in_process_at'
            day=parse_timestamp(raw[field]).astimezone(MSK).date()
            if not start<=day<=end:raise ValueError('Posting outside requested cohort dates')
            rows.append(dict(posting_number=identifier,order_number=raw['order_number'],status=raw['status'],
                cohort_date=str(day),date_basis=field,products=[dict(sku=p['sku'],quantity=p['quantity']) for p in raw['products']]))
        if not more:return rows
        if not following or following in seen:raise ValueError('Posting cursor did not advance')
        seen.add(following);cursor=following
    raise ValueError('Posting pagination budget reached')


def quantity(value):
    q=number(value)
    if q<=0 or q!=q.to_integral_value():raise ValueError('Invalid posting quantity')
    return q


def match_ozon_cohorts(postings,accruals):
    groups={};identities=set();seen=set()
    for post in postings:
        if post['posting_number'] in identities:raise ValueError('Duplicate posting across schemes')
        identities.add(post['posting_number'])
        for product in post['products']:
            sku=str(product['sku']);key=(post['posting_number'],sku)
            target=groups.setdefault(key,dict(sku=sku,date=post['cohort_date'],ordered=ZERO,cancelled=ZERO,sold=ZERO,returned=ZERO,issues=[]))
            if target['date']!=post['cohort_date']:target['issues'].append('split_order_multiple_cohort_dates')
            q=quantity(product['quantity']);target['ordered']+=q
            if post['status']=='cancelled':target['cancelled']+=q
    for row in accruals:
        identifier=str(row['accrual_id'])
        if identifier in seen:raise ValueError('Duplicate cohort financial accrual')
        seen.add(identifier)
        for product in (row.get('posting') or {}).get('products',[]):
            commission=product.get('commission')
            if commission is None:continue
            key=(row['unit_number'],str(product['sku']));target=groups.get(key)
            if target is None:continue
            amount=money(commission['sale_amount']);q=quantity(product['quantity'])
            if not amount:target['issues'].append('zero_amount_trade_direction_unknown')
            else:target['sold' if amount>0 else 'returned']+=q
    output={}
    for row in groups.values():
        if row['sold']+row['cancelled']>row['ordered'] or row['returned']>row['sold']:
            row['issues'].append('financial_quantity_exceeds_ordered_scope')
        target=output.setdefault(row['date'],{}).setdefault(row['sku'],dict(ordered_units=ZERO,
            cohort_buyouts=ZERO,cohort_cancellations=ZERO,cohort_pending=ZERO,cohort_returns=ZERO,
            cohort_complete=True,issues=[]))
        target['ordered_units']+=row['ordered'];target['cohort_complete'] &= not row['issues']
        target['issues'].extend(row['issues'])
        target['cohort_buyouts']+=row['sold']-row['returned']
        target['cohort_cancellations']+=row['cancelled']+row['returned']
        target['cohort_pending']+=row['ordered']-row['sold']-row['cancelled']
        target['cohort_returns']+=row['returned']
    for day in output.values():
        for row in day.values():
            for key,value in list(row.items()):
                if key not in ('issues','cohort_complete'):
                    row[key]=str(value) if row['cohort_complete'] or key=='ordered_units' else None
    return output


def attach_cohorts(periods,cohorts):
    """Attach only cohorts whose SKU quantities equal the independent analytics count."""
    for period in periods:
        sums={}
        for day,products in cohorts.items():
            if not period['date_from']<=day<=period['date_to']:continue
            for sku,row in products.items():
                target=sums.setdefault(sku,dict(ordered_units=ZERO,cohort_buyouts=ZERO,cohort_cancellations=ZERO,cohort_pending=ZERO,cohort_returns=ZERO,cohort_complete=True))
                target['cohort_complete'] &= row['cohort_complete']
                for key in target.keys()-{'cohort_complete'}:
                    if row[key] is not None:target[key]+=number(row[key])
        period['cohort_unmatched_ordered_units']=str(sum((row['ordered_units'] for sku,row in sums.items() if sku not in period['rows']),ZERO))
        for sku,target in period['rows'].items():
            row=sums.get(sku)
            if row is None and number(target['ordered_units'])==0:
                row=dict(ordered_units=ZERO,cohort_buyouts=ZERO,cohort_cancellations=ZERO,cohort_pending=ZERO,cohort_returns=ZERO,cohort_complete=True)
            matched=row is not None and row['ordered_units']==number(target['ordered_units']) and row['cohort_complete']
            target.update(cohort_complete=matched,cohort_orders_match_analytics=bool(row and row['ordered_units']==number(target['ordered_units'])))
            for key in ('cohort_buyouts','cohort_cancellations','cohort_pending','cohort_returns'):
                target[key]=str(row[key]) if matched else None
