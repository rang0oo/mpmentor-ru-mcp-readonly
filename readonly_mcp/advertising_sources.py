"""Scoped advertising reads. Marketplace balances are separate from statistics."""
from readonly_mcp import collection
import asyncio
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
from readonly_mcp.ozon_advertising import request as perf_request
from readonly_mcp.advertising_analysis import parse_ozon_expenses,parse_wb_stats
from readonly_mcp.advertising_jobs import make_plan
from readonly_mcp.rnp_economics import wb_sales
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.wb_advertising_enrichment import collect_media,collect_clusters,resolve_missing
from readonly_mcp.wb_advertising_details import msk_date


async def wb_request(operation,*,query=None,body=None):
    from wb_mcp import server
    spec=server.catalog.get(operation)
    if spec is None or spec.safety!='read':raise ValueError('Expected a read-only WB endpoint')
    async def fetch():
        result=await asyncio.wait_for(server.client.call_spec(spec,query=query,json_body=body),timeout=45)
        if not result.get('ok'):raise ValueError('WB advertising source unavailable')
        return result['data']
    return await collection.read(['wb',operation,query,body],fetch)


def performance_cabinet():
    from ozon_perf_mcp import server
    return server.client.config.store.list_cabinets(server.client.config.name).get('active')


async def start_ozon(start,end):
    control=await collection.read(['ozonperf','expense',str(start),str(end)],lambda:perf_request('ozonperf_get_api_client_statistics_expense',query=dict(dateFrom=str(start),dateTo=str(end))))
    parsed=parse_ozon_expenses(control,start,end)
    inventory=[];seen=set()
    for page in range(1,21):
        response=await collection.read(['ozonperf','campaigns',page],lambda:perf_request('ozonperf_get_api_client_campaign',query=dict(page=page,pageSize=1000)))
        total=int(response['total']);batch=response['list']
        for row in batch:
            if row['id'] in seen:raise ValueError('Repeated Ozon campaign inventory page')
            seen.add(row['id']);inventory.append(row)
        if len(inventory)==total:break
        if not batch or len(inventory)>total:raise ValueError('Incomplete Ozon campaign inventory')
    else:raise ValueError('Ozon campaign inventory request budget reached')
    return dict(controls=parsed['campaigns'],control_days=parsed['days'],control_csv=control,
                inventory=inventory,jobs=make_plan(parsed['campaigns'],inventory),complete=False,
                performance_cabinet=performance_cabinet(),control_complete=True)


async def collect_wb(start,end,*,pause=20):
    inventory=await wb_request('wb_adv_count');groups=inventory.get('adverts') or []
    all_ids=[item['advertId'] for group in groups for item in group['advert_list']]
    if len(all_ids)!=len(set(all_ids)) or len(all_ids)!=inventory['all']:
        raise ValueError('Incomplete WB advertising inventory')
    ids=sorted(item['advertId'] for group in groups if group['status'] in (7,9,11)
               for item in group['advert_list'] if group['status']!=7 or msk_date(item['changeTime'])>=start)
    stats=[];returned=set()
    for offset in range(0,len(ids),50):
        if offset:await collection.sleep(pause)
        chunk=ids[offset:offset+50]
        batch=await wb_request('wb_get_adv_fullstats',query=dict(ids=','.join(map(str,chunk)),beginDate=str(start),endDate=str(end)))
        if not isinstance(batch,list) or any(row['advertId'] not in chunk for row in batch):
            raise ValueError('Unexpected WB campaign statistics')
        returned.update(row['advertId'] for row in batch);stats.extend(batch)
    fragments=parse_wb_stats(stats,start,end)
    controls={str(row['advertId']):str(row['sum']) for row in stats}
    media=await collect_media(wb_request,start,end,profile_currency='RUB' if stats else None)
    controls.update(media['controls']);fragments.extend(media['fragments'])
    billed=None;billing_status='unavailable';billed_ids=set();billing_inventory_verified=False;history=[]
    try:
        # Minimum API interval is one day; include the next boundary and filter source timestamps.
        history=await wb_request('wb_get_adv_upd',query={'from':str(start),'to':str(end+timedelta(days=1))})
        if not isinstance(history,list):raise ValueError('Invalid billing inventory')
        billing_inventory_verified=all(type(r.get('advertId')) is int and r['advertId']>0 for r in history)
        if billing_inventory_verified:billed_ids={r['advertId'] for r in history}
        if any(not r.get('updTime') or r.get('currency')!='RUB' for r in history):
            raise ValueError('Unverifiable billing date/currency')
        filtered=[r for r in history if start<=msk_date(r['updTime'])<=end]
        billed=str(sum((Decimal(str(r['updSum'])) for r in filtered),Decimal(0)))
        billing_status='read_separately_not_added'
    except (ValueError,KeyError,TypeError,asyncio.TimeoutError):pass
    missing=set(ids)-returned
    paused=set()
    for group in groups:
        if group['status']!=11:continue
        for item in group['advert_list']:
            try:
                if msk_date(item['changeTime'])<start:paused.add(item['advertId'])
            except (ValueError,KeyError,TypeError):pass
    resolution=await resolve_missing(wb_request,missing,paused,start,end,billed_ids=billed_ids,
        billing_verified=billing_inventory_verified,pause=pause)
    clusters=await collect_clusters(wb_request,fragments,start,end)
    return dict(controls=controls,fragments=fragments,
        control_complete=not resolution['unresolved'] and media['complete'],clusters=clusters,
        source=dict(kind='WB fullstats and WB Media statistics',media_scope_complete=media['complete'],
            media_campaigns_requested=media.get('campaigns_requested'),media_issues=media['issues'],
            campaigns_requested=len(ids),campaigns_returned=len(returned),
            missing_campaign_ids=resolution['unresolved'],
            campaigns_absent_from_v3=sorted(missing),campaigns_inactive_whole_period=resolution['inactive'],
            inactive_campaign_evidence=resolution['evidence'],
            coverage_basis='reported statistics plus unchanged inactive-period exclusions; not a final financial settlement',
            billed_expense_rub=billed,billing_status=billing_status,billing_inventory_verified=billing_inventory_verified,
            statistics_minus_billed_rub=str(sum((Decimal(v) for v in controls.values()),Decimal(0))-Decimal(billed)) if billed is not None else None,
            billing_warning='Statistics and billing have different dates/scopes; variance is not proof of missing costs.'),
        raw=dict(inventory=inventory,stats=stats,media=media,missing_resolution=resolution,
                 cluster_responses=clusters.get('raw',[]),billing_history=history))



async def seller_bases(market,start,end):
    from readonly_mcp.rnp import get_product_rnp,source
    from wb_mcp import server
    from readonly_mcp.expense_sources import collect_expenses
    from readonly_mcp.expense_ledger import normalize_ozon
    cabinet=active_cabinet(market)
    orders=await get_product_rnp(market=market,start_date=start,end_date=end,limit=1000,include_economics=False)
    orders=orders.model_dump(mode='json') if hasattr(orders,'model_dump') else orders
    report=orders['markets']['WB' if market=='wb' else 'Ozon']
    if report['status']!='ok':raise ValueError('Seller order base unavailable')
    bases={r['sku']:dict(ordered_rub=str(r['ordered_rub']),sales_rub='0',realized_rub='0') for r in report['rows']}
    complete=not report.get('display_truncated',True)
    if market=='wb':
        sales=await wb_sales(source(server,'wb_stats_sales'),start,end)
        for sku,row in sales['rows'].items():
            item=bases.setdefault(sku,dict(ordered_rub='0'))
            item.update(sales_rub=str(row['sales_rub']),realized_rub=str(row['realized_rub']))
    else:
        raw,types,meta=await collect_expenses('ozon',start,end)
        for op in normalize_ozon(raw,types):
            for row in op['entries']:
                if row['category']!='sales':continue
                if row['sku'] is None:complete=False;continue
                item=bases.setdefault(row['sku'],dict(ordered_rub='0',sales_rub='0',realized_rub='0'))
                amount=Decimal(row['signed_amount'])
                item['realized_rub']=str(Decimal(item['realized_rub'])+amount)
                if amount>0:item['sales_rub']=str(Decimal(item['sales_rub'])+amount)
    if active_cabinet(market)!=cabinet:raise ValueError('Seller cabinet changed during base collection')
    return bases,complete,report.get('cabinet',cabinet)
