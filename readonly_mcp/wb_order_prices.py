"""Operational WB order prices. Never used as realized revenue or profit."""
import asyncio,time
from datetime import date,datetime,timezone,timedelta
from decimal import Decimal
from readonly_mcp import collection
from readonly_mcp.expense_ledger import number

FIELDS=('srid','nmId','date','lastChangeDate','priceWithDisc','finishedPrice','spp')


def price_days(rows,start,end):
    seen=set();groups={}
    for row in rows:
        identity=row['srid']
        if not identity or identity in seen:raise ValueError('Duplicate price order')
        seen.add(identity);day=row['date'][:10];date.fromisoformat(day)
        if not start<=day<=end:continue
        sku=str(row['nmId'])
        if not sku.isdigit() or sku=='0':raise ValueError('Invalid price SKU')
        group=groups.setdefault((sku,day),dict(count=0,before=Decimal(0),after=Decimal(0),spp=Decimal(0),valid=True))
        group['count']+=1
        try:
            before=number(row['priceWithDisc']);after=number(row['finishedPrice']);spp=number(row['spp'])
            if before<=0 or after<=0 or not 0<=spp<=100:raise ValueError('Unsettled order price')
            group['before']+=before;group['after']+=after;group['spp']+=spp
        except (ValueError,KeyError,TypeError):group['valid']=False
    return [dict(sku=sku,date=day,price_sample_units=g['count'],
        order_price_before_spp=str(g['before']/g['count']) if g['valid'] else None,
        order_customer_price=str(g['after']/g['count']) if g['valid'] else None,
        spp_percent=str(g['spp']/g['count']) if g['valid'] else None) for (sku,day),g in sorted(groups.items())]


async def collect_order_prices(start,end):
    from wb_mcp import server
    if (datetime.now(timezone(timedelta(hours=3))).date()-start).days>89:return dict(status='outside_retention',days=[],raw=[])
    spec=server.catalog.get('wb_stats_orders')
    if not spec or spec.safety!='read':raise ValueError('Read-only order prices unavailable')
    cursor=str(start);seen={};last=0;raw=[];revisions=0
    for _ in range(100):
        query={'dateFrom':cursor,'flag':0}
        async def pace():
            task=collection.current();stamp=task.run.get('wb_order_prices_last_attempt',0) if task else last
            wait=max(0,60-(time.time()-stamp))
            collection.ensure_budget(collection.REQUEST_RESERVE+wait)
            if wait:await asyncio.sleep(wait)
        async def fetch():
            nonlocal last
            last=time.time();task=collection.current()
            if task:task.run['wb_order_prices_last_attempt']=last;task.save()
            result=await server.client.call_spec(spec,query=query)
            if not result.get('ok'):raise ValueError('Order prices source unavailable')
            if not isinstance(result['data'],list):raise ValueError('Invalid order prices page')
            return [{k:r[k] for k in FIELDS if k in r} for r in result['data']]
        batch=await collection.read(['wb','order_prices',query],fetch,before_fetch=pace)
        raw.append(dict(operation_id='wb_stats_orders',query=query,rows=batch))
        if not batch:break
        next_cursor=max(r['lastChangeDate'] for r in batch)
        if next_cursor<=cursor:raise ValueError('Order price cursor did not advance')
        for row in batch:
            key=row['srid']
            if key in seen and seen[key]!=row:
                old=seen[key]
                if (old['nmId'],old['date'])!=(row['nmId'],row['date']) or row['lastChangeDate']<=old['lastChangeDate']:
                    raise ValueError('Conflicting order price revision')
                revisions+=1
            seen[key]=row
        cursor=next_cursor
    else:raise ValueError('Order prices pagination budget reached')
    days=price_days(list(seen.values()),str(start),str(end))
    return dict(status='collected',days=days,raw=raw,updated_order_revisions=revisions,retrieved_at=datetime.now(timezone.utc).isoformat(),
        note='Оперативные заказы WB могут не включать неподтверждённые оплаты. Цены и СПП применяются только при полном совпадении числа единиц SKU/день с воронкой. Не финансовая выручка.')
