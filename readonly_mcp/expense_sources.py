"""Bounded on-demand financial reads. Exhaustion is explicit, never inferred from page size."""
from readonly_mcp import collection
import asyncio
from datetime import timedelta


def payload(response):
    if not response.get('ok'):
        raise ValueError('Financial source unavailable: '+str(response.get('error_type','unknown')))
    return response.get('data')


async def fetch_wb(request,start,end,*,pause=60,max_pages=50):
    rows=[];cursor=0
    for page in range(max_pages):
        if page: await collection.sleep(pause)
        response=await request(dict(dateFrom=str(start),dateTo=str(end),period='daily',limit=100000,rrdId=cursor))
        data=payload(response)
        if response.get('status')==204 or data==[]:
            return rows,dict(pages=page+1,pagination_complete=True,exhaustion='204_or_empty_array',report_period='daily')
        if not isinstance(data,list): raise ValueError('Invalid WB detail page; expected array')
        next_cursor=max(row['rrdId'] for row in data)
        if type(next_cursor) is not int or next_cursor<=cursor: raise ValueError('WB financial cursor did not advance')
        if any(type(row['rrdId']) is not int or row['rrdId']<=cursor for row in data):
            raise ValueError('WB financial page overlaps previous page')
        rows.extend(data);cursor=next_cursor
    raise ValueError('WB financial pagination budget reached')


async def fetch_ozon(request,start,end,*,max_pages=200):
    rows=[];pages=0;day=start
    while day<=end:
        cursor='';seen=set()
        while True:
            if pages>=max_pages: raise ValueError('Ozon financial pagination budget reached')
            data=payload(await request(dict(date=str(day),last_id=cursor)));pages+=1
            batch=data['accruals'];following=data['last_id']
            if not isinstance(batch,list) or not isinstance(following,str): raise ValueError('Invalid Ozon accrual page')
            if any(row['date'][:10]!=str(day) for row in batch): raise ValueError('Ozon accrual date outside requested day')
            rows.extend(batch)
            if not following: break
            if following in seen: raise ValueError('Repeated Ozon cursor')
            seen.add(following);cursor=following
        day+=timedelta(days=1)
    return rows,dict(pages=pages,pagination_complete=True,exhaustion='empty_last_id_for_each_day')


async def collect_expenses(market,start,end):
    from wb_mcp import server as wb
    from ozon_mcp import server as ozon
    server=wb if market=='wb' else ozon
    async def call(operation,body):
        spec=server.catalog.get(operation)
        if spec is None or spec.safety!='read': raise ValueError('Read-only financial endpoint is unavailable')
        async def fetch():
            result=await asyncio.wait_for(server.client.call_spec(spec,json_body=body),timeout=45)
            payload(result)
            return result
        return await collection.read([market,operation,body],fetch)
    if market=='wb':
        operation='wb_post_api_finance_sales_reports_detailed'
        rows,meta=await fetch_wb(lambda body:call(operation,body),start,end)
        types={}
    else:
        operation='ozon_finance_accrual_by_day'
        dictionary=payload(await call('ozon_finance_accrual_types',{}))['accrual_types']
        types={row['id']:row['name'] for row in dictionary}
        if len(types)!=len(dictionary): raise ValueError('Duplicate Ozon type identity')
        rows,meta=await fetch_ozon(lambda body:call(operation,body),start,end)
    try:
        control=await collect_control(market,call,start,end,rows)
    except (ValueError,KeyError,TypeError,asyncio.TimeoutError) as error:
        control=dict(status='unavailable',error_type=type(error).__name__)
    return rows,types,dict(**meta,operation_id=operation,control=control)


async def collect_control(market,call,start,end,rows,*,pause=60):
    """Fetch a separate report; Ozon may require bounded supplementary accrual days."""
    if market=='wb':
        anchors=[];offset=0
        while True:
            await collection.sleep(pause)
            response=await call('wb_post_api_finance_sales_reports_list',dict(
                dateFrom=str(start),dateTo=str(end),period='daily',limit=1000,offset=offset))
            batch=payload(response)
            if response.get('status')==204:batch=[]
            if not isinstance(batch,list):raise ValueError('Invalid WB control page')
            anchors.extend(batch)
            if len(batch)<1000:break
            offset+=len(batch)
            if offset>=50000:raise ValueError('WB control pagination budget reached')
        return dict(status='available',reports=anchors,date_from=str(start),date_to=str(end))
    details=[];page=1
    while True:
        result=payload(await call('ozon_get_financial',dict(date=dict(
            **{'from':str(start)+'T00:00:00Z','to':str(end)+'T23:59:59Z'}),
            page=page,page_size=100,with_details=True)))['result']
        if any(row['currency_code']!='RUB' for row in result['cash_flows']):
            raise ValueError('Ozon control currency mismatch')
        details.extend(result['details'])
        count=result['page_count']
        if type(count) is not int or not 0<=count<=10:raise ValueError('Invalid Ozon control page count')
        if page>=count:break
        page+=1
    if not details:return dict(status='unavailable',reason='no_control_periods')
    from datetime import date
    first=date.fromisoformat(min(r['period']['begin'][:10] for r in details))
    last=date.fromisoformat(max(r['period']['end'][:10] for r in details))
    if first>start or last<end or (last-first).days>44:
        raise ValueError('Ozon control period does not cover requested bounded dates')
    supplementary=[]
    for begin,finish in ((first,start-timedelta(days=1)),(end+timedelta(days=1),last)):
        if begin<=finish:
            extra,_=await fetch_ozon(lambda body:call('ozon_finance_accrual_by_day',body),begin,finish)
            supplementary.extend(extra)
    return dict(status='available',details=details,date_from=str(first),date_to=str(last),
                supplementary_rows=supplementary,pages=page)
