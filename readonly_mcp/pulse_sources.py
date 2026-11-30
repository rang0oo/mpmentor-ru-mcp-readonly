"""Native seller funnel history with checked schemas, dates and explicit exhaustion."""
from readonly_mcp import collection
import asyncio
from datetime import date,timedelta
from readonly_mcp.expense_ledger import number,ZERO

WB_FIELDS={'opens':'openCount','carts':'cartCount','ordered_units':'orderCount','ordered_rub':'orderSum',
    'cohort_buyouts':'buyoutCount','cohort_buyout_rub':'buyoutSum','cohort_cancellations':'cancelCount'}
OZON_METRICS=['ordered_units','revenue','hits_view_search','hits_view_pdp','hits_tocart_pdp','delivered_units','returns','cancellations']
_WB_LAST_ATTEMPT={}


def windows(start,end,count):
    delta=end-start+timedelta(days=1)
    return [(start-i*delta,end-i*delta) for i in range(count+1)]


def nonnegative(value,field):
    parsed=number(value)
    if parsed<0 or (field not in ('ordered_rub','revenue','cohort_buyout_rub') and parsed!=parsed.to_integral_value()):
        raise ValueError('Invalid funnel counter')
    return str(parsed)


async def fetch_wb_periods(request,start,end,*,history_periods=10):
    periods=windows(start,end,history_periods);result=[]
    for offset in range(0,len(periods),2):
        pair=periods[offset:offset+2]
        if len(pair)==1:pair.append((pair[0][0]-(end-start+timedelta(days=1)),pair[0][0]-timedelta(days=1)))
        reports=[dict(date_from=str(a),date_to=str(b),rows={},complete=True,cohort_basis='order_date') for a,b in pair]
        page_offset=0
        for _ in range(200):
            body=dict(selectedPeriod=dict(start=str(pair[0][0]),end=str(pair[0][1])),
                pastPeriod=dict(start=str(pair[1][0]),end=str(pair[1][1])),skipDeletedNm=False,
                orderBy=dict(field='orderSum',mode='desc'),limit=1000,offset=page_offset)
            data=(await request('wb_analytics_funnel',body))['data']
            if data['currency']!='RUB' or not isinstance(data['products'],list):raise ValueError('Invalid WB funnel page')
            batch=data['products']
            if not batch:break
            for product in batch:
                sku=str(product['product']['nmId'])
                if not sku.isdigit() or sku=='0':raise ValueError('Invalid funnel SKU')
                for report,name in zip(reports,('selected','past')):
                    raw=product['statistic'][name]
                    if raw['period']!=dict(start=report['date_from'],end=report['date_to']):raise ValueError('WB funnel period mismatch')
                    if sku in report['rows']:raise ValueError('Duplicate WB funnel SKU')
                    report['rows'][sku]=dict(sku=sku,article=product['product'].get('vendorCode'),name=product['product']['title'],
                        **{field:nonnegative(raw[source],field) for field,source in WB_FIELDS.items()},search_views=None)
            page_offset+=len(batch)
        else:raise ValueError('WB funnel pagination budget reached')
        result.extend(reports[:min(2,len(periods)-offset)])
    return result


async def fetch_ozon_analytics(request,start,end,metrics):
    rows=[];seen=set();control=None
    for offset in range(0,200000,1000):
        result=(await request('ozon_analytics_data',dict(date_from=str(start),date_to=str(end),
            dimension=['sku','day'],metrics=metrics,sort=[dict(key='revenue',order='DESC')],limit=1000,offset=offset)))['result']
        batch=result['data']
        totals=result.get('totals')
        if totals==[] and not batch and (control is not None or rows or metrics==['ordered_units','revenue']):totals=None
        if totals is not None:
            if len(totals)!=len(metrics):raise ValueError('Ozon metric width mismatch')
            parsed=[number(v) for v in totals]
            if control is not None and control!=parsed:raise ValueError('Ozon control changed during pagination')
            control=parsed
        batch=result['data']
        if not isinstance(batch,list):raise ValueError('Invalid Ozon analytics page')
        if not batch:break
        for row in batch:
            if len(row['metrics'])!=len(metrics) or len(row['dimensions'])!=2:raise ValueError('Ozon metric width mismatch')
            product,day=row['dimensions'];sku=str(product['id']);stamp=day['id'];key=(sku,stamp)
            try:
                if date.fromisoformat(stamp).isoformat()!=stamp:raise ValueError('noncanonical')
            except (ValueError,TypeError):raise ValueError('Invalid Ozon analytics date') from None
            if not str(start)<=stamp<=str(end) or not sku.isdigit() or sku=='0':raise ValueError('Ozon analytics identity/date mismatch')
            if key in seen:raise ValueError('Duplicate Ozon SKU/day')
            seen.add(key)
            rows.append(dict(sku=sku,date=stamp,name=product['name'],**{k:nonnegative(v,k) for k,v in zip(metrics,row['metrics'])}))
    else:raise ValueError('Ozon analytics pagination budget reached')
    if control is not None and any(sum((number(r[k]) for r in rows),ZERO)!=control[i] for i,k in enumerate(metrics)):
        raise ValueError('Ozon analytics control totals mismatch')
    return rows


async def collect_pulse(market,start,end,history_periods=10,*,cached_reads=None,checkpoint=None):
    from datetime import datetime,timezone
    from time import time
    from wb_mcp import server as wb
    from ozon_mcp import server as ozon
    from readonly_mcp.expense_sources import fetch_ozon
    from readonly_mcp.pulse_cohorts import fetch_postings,match_ozon_cohorts,attach_cohorts
    from readonly_mcp.business_store import encoded
    cached_reads=[] if collection.current() is not None else (cached_reads or [])
    lookup={encoded(dict(operation_id=r['operation_id'],body=r['body'])):r for r in cached_reads if 'data' in r}
    server=wb if market=='wb' else ozon;raw=[]
    async def call(operation,body):
        key=encoded(dict(operation_id=operation,body=body))
        if market=='wb' and key in lookup:
            record=lookup[key];raw.append(record)
            return record['data']
        spec=server.catalog.get(operation)
        if spec is None or spec.safety!='read':raise ValueError('Read-only funnel source unavailable')
        cabinet=server.client.config.store.list_cabinets(server.client.config.name).get('active') or 'environment credentials'
        async def pace():
            task=collection.current();stamp=max(_WB_LAST_ATTEMPT.get(cabinet,0),task.run.get('wb_funnel_last_attempt',0) if task else 0)
            wait=max(0,20-(time()-stamp));collection.ensure_budget(collection.REQUEST_RESERVE+wait)
            if wait:await asyncio.sleep(wait)
        async def fetch():
            if market=='wb':
                _WB_LAST_ATTEMPT[cabinet]=time();task=collection.current()
                if task:task.run['wb_funnel_last_attempt']=_WB_LAST_ATTEMPT[cabinet];task.save()
            reply=await asyncio.wait_for(server.client.call_spec(spec,json_body=body),timeout=90)
            if not reply.get('ok'):raise ValueError('Funnel source unavailable: '+str(reply.get('error_type')))
            data=reply['data']
            if operation in ('ozon_fbo_list','ozon_fbs_list'):
                data={**{k:data[k] for k in ('cursor','has_next')},'postings':[
                    {**{k:r[k] for k in ('posting_number','order_number','status')},
                     **{k:r[k] for k in ('created_at','in_process_at') if k in r},
                     'products':[dict(sku=p['sku'],quantity=p['quantity']) for p in r['products']]}
                    for r in data['postings']]}
            return data
        data=await collection.read([market,operation,body],fetch,before_fetch=pace if market=='wb' else None)
        # Customer/address fields in shipment responses are deliberately not persisted.
        if operation in ('ozon_fbo_list','ozon_fbs_list','ozon_finance_accrual_by_day'):
            raw.append(dict(operation_id=operation,body=body,row_count=len(data.get('postings',data.get('accruals',[])))))
        else:raw.append(dict(operation_id=operation,body=body,data=data,retrieved_at=datetime.now(timezone.utc).isoformat()))
        if checkpoint is not None and market=='wb':checkpoint(raw)
        return data
    if market=='wb':
        periods=await fetch_wb_periods(call,start,end,history_periods=history_periods)
        for period in periods:
            for row in period['rows'].values():row['cohort_complete']=True
        from readonly_mcp.daily_orders import attach_wb_daily
        try:await attach_wb_daily(call,periods[0])
        except (ValueError,KeyError,TypeError,asyncio.TimeoutError):periods[0]['daily_control']={'status':'unavailable'}
        from readonly_mcp.wb_order_prices import collect_order_prices
        try:prices=await collect_order_prices(start,end)
        except (ValueError,KeyError,TypeError,asyncio.TimeoutError):prices={'status':'unavailable','days':[],'raw':[]}
        raw.extend(prices.pop('raw',[]));periods[0]['order_prices']=prices
        return dict(periods=periods,raw=raw,funnel_status='available',cohort_status='native_order_cohort',history_complete=True)
    span=windows(start,end,history_periods);history_complete=True;history_error=None
    for candidate in (span,span[:2]):
        first=candidate[-1][0];extras_status='available';funnel_error=None
        try:
            try:daily=await fetch_ozon_analytics(call,first,end,OZON_METRICS)
            except (ValueError,KeyError,asyncio.TimeoutError) as error:
                funnel_error=str(error);extras_status='unavailable_or_schema_mismatch'
                daily=await fetch_ozon_analytics(call,first,end,['ordered_units','revenue'])
            if candidate is not span:history_complete=False
            span=candidate;break
        except (ValueError,KeyError,asyncio.TimeoutError) as error:
            if candidate is not span:raise
            history_error=str(error)
    periods=[]
    fields={'ordered_units':'ordered_units','ordered_rub':'revenue','search_views':'hits_view_search',
        'opens':'hits_view_pdp','carts':'hits_tocart_pdp','calendar_delivered':'delivered_units',
        'calendar_returns':'returns','calendar_cancellations':'cancellations'}
    for a,b in span:
        products={}
        for row in daily:
            if not str(a)<=row['date']<=str(b):continue
            target=products.setdefault(row['sku'],dict(sku=row['sku'],name=row['name'],article=None,
                **{k:ZERO if v in row else None for k,v in fields.items()}))
            for k,v in fields.items():
                if v in row:target[k]+=number(row[v])
        periods.append(dict(date_from=str(a),date_to=str(b),rows={sku:{k:str(v) if k in fields and v is not None else v for k,v in r.items()} for sku,r in products.items()},
            complete=True,cohort_basis='posting_created_at_FBO_or_in_process_at_FBS',daily=[r for r in daily if str(a)<=r['date']<=str(b)]))
    cohort_status='unavailable';cohort_raw={};cohort_error=None
    try:
        observation_end=datetime.now(timezone(timedelta(hours=3))).date()-timedelta(days=1)
        if (observation_end-first).days>=120:raise ValueError('Cohort observation window exceeds bounded 120 days')
        posts=[]
        for operation in ('ozon_fbo_list','ozon_fbs_list'):posts.extend(await fetch_postings(call,operation,first,end))
        async def financial(body):return dict(ok=True,data=await call('ozon_finance_accrual_by_day',body))
        accruals,_=await fetch_ozon(financial,first,observation_end)
        minimal=[dict(accrual_id=r['accrual_id'],date=r['date'],unit_number=r['unit_number'],posting=dict(products=[
            dict(sku=p['sku'],quantity=p['quantity'],commission=dict(sale_amount=p['commission']['sale_amount']))
            for p in (r.get('posting') or {}).get('products',[]) if p.get('commission') is not None]))
            for r in accruals if (r.get('posting') or {}).get('products')]
        cohorts=match_ozon_cohorts(posts,minimal);cohort_raw=dict(postings=posts,financial=minimal,financial_observed_through=str(observation_end))
        attach_cohorts(periods,cohorts)
        cohort_status='exact_posting_sku_join_with_analytics_quantity_check'
    except (ValueError,KeyError,TypeError,asyncio.TimeoutError) as error:cohort_error=str(error)
    return dict(periods=periods,raw=raw,cohort_raw=cohort_raw,funnel_status=extras_status,
        cohort_status=cohort_status,cohort_observed_through=cohort_raw.get('financial_observed_through'),cohort_error=cohort_error,funnel_error=funnel_error,history_complete=history_complete,history_error=history_error)
