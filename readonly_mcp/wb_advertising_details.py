"""Verified WB Media/cluster contracts. Their nested totals are never extra expenses."""
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
from readonly_mcp.expense_ledger import number
from readonly_mcp.rnp_economics import percent
from readonly_mcp.marketplace_time import parse_timestamp

ZERO=Decimal(0)
MSK=timezone(timedelta(hours=3))


def msk_date(value):
    stamp=parse_timestamp(value)
    return stamp.astimezone(MSK).date()


def parse_media_stats(payload,campaign_id,start,end,*,profile_currency):
    if profile_currency!='RUB':raise ValueError('Media currency must be verified for the seller profile')
    expected={str(start+timedelta(days=i)) for i in range((end-start).days+1)}
    if not isinstance(payload,list) or len(payload)!=1:raise ValueError('Expected one requested media campaign')
    report=payload[0]
    if (not isinstance(report.get('dates'),list) or set(report['dates'])!=expected or
        len(report['dates'])!=len(expected) or 'stats' not in report):
        raise ValueError('Media response dates or campaign not verified')
    if report.get('advertId',campaign_id)!=campaign_id:raise ValueError('Media campaign mismatch')
    total=ZERO;metrics={k:ZERO for k in ('views','clicks','carts','attributed_orders')};days=[];banners=set()
    for banner in report['stats']:
        identifier=banner['item_id']
        if identifier in banners:raise ValueError('Duplicate media banner')
        banners.add(identifier)
        if banner.get('currency','RUB')!='RUB':raise ValueError('Unexpected media currency')
        expense=number(banner.get('expenses'));daily_total=ZERO;keys=set()
        counters={k:ZERO for k in metrics};complete={k:True for k in metrics}
        for day in banner['daily_stats']:
            stamp=str(msk_date(day['date']))
            if stamp not in expected:raise ValueError('Media daily statistics outside requested dates')
            for app in day['app_type_stats']:
                key=(stamp,app['app_type'])
                if key in keys:raise ValueError('Repeated media day/platform')
                keys.add(key)
                for index,row in enumerate(app['stats']):
                    value=number(row.get('price'));daily_total+=value
                    item=dict(date=stamp,banner_id=identifier,platform=app['app_type'],segment=index,expense_rub=str(value))
                    for field,source in [('views','views'),('clicks','clicks'),('carts','atbs'),('attributed_orders','orders')]:
                        counter=number(row[source]) if row.get(source) is not None else None
                        if counter is not None and (counter<0 or counter!=counter.to_integral_value()):raise ValueError('Invalid media counter')
                        if counter is None:complete[field]=False
                        else:counters[field]+=counter
                        item[field]=str(counter) if counter is not None else None
                    days.append(item)
        if daily_total!=expense:raise ValueError('Media daily expenses differ from banner control')
        for field,source in [('views','views'),('clicks','clicks'),('carts','atbs'),('attributed_orders','orders')]:
            declared=number(banner[source]) if banner.get(source) is not None else None
            if declared is not None:
                if declared<0 or declared!=declared.to_integral_value():raise ValueError('Invalid media banner counter')
                if complete[field] and declared!=counters[field]:raise ValueError('Media counters differ from banner control')
            value=declared if declared is not None else counters[field] if complete[field] else None
            if value is None:metrics[field]=None
            elif metrics[field] is not None:metrics[field]+=value
        # expenses, price and all_budget describe overlapping levels; only expenses is booked.
        total+=expense
    metric_result={k:str(v) if v is not None else None for k,v in metrics.items()}
    metric_result.update(ctr_percent=percent(metrics['clicks'],metrics['views']),
        cpc_rub=str(total/metrics['clicks']) if metrics['clicks'] else None,
        cpo_rub=str(total/metrics['attributed_orders']) if metrics['attributed_orders'] else None)
    return dict(campaign_id='media:'+str(campaign_id),scope='wb_media',expense_rub=str(total),
        products=[],shared_scope=True,days=days,metrics=metric_result,
        warning='WB Media banner statistics contain no verified historical SKU breakdown. Current banner nms are not used for historical allocation.')


def parse_clusters(payload,pairs,start,end):
    rows=[];seen=set();item_pairs=set();expense=ZERO
    if not isinstance(payload.get('items'),list):raise ValueError('Invalid cluster response')
    for item in payload['items']:
        pair=(item['advertId'],item['nmId'])
        if pair not in pairs or pair in item_pairs:raise ValueError('Unexpected or duplicate cluster pair')
        item_pairs.add(pair)
        daily=item.get('dailyStats',[])
        if not isinstance(daily,list):raise ValueError('Invalid cluster daily statistics')
        for day in daily:
            stamp=date.fromisoformat(day['date']);stat=day['stat'];query=stat['normQuery']
            key=(*pair,str(stamp),query)
            if not isinstance(query,str) or not query.strip() or not start<=stamp<=end or key in seen:
                raise ValueError('Invalid or duplicate cluster identity/date')
            if stat.get('currency')!='RUB':raise ValueError('Unverified cluster currency')
            seen.add(key);value=number(stat.get('spend'));expense+=value
            counters={}
            for name,field in [('clicks','clicks'),('carts','atbs'),('attributed_orders','orders'),('attributed_units','shks'),('views','views')]:
                counter=number(stat[field]) if stat.get(field) is not None else None
                if counter is not None and (counter<0 or counter!=counter.to_integral_value()):
                    raise ValueError('Invalid cluster counter')
                counters[name]=counter
            clicks=counters['clicks'];orders=counters['attributed_orders']
            position=number(stat['avgPos']) if stat.get('avgPos') is not None else None
            if position is not None and position<0:raise ValueError('Invalid cluster position')
            rows.append(dict(campaign_id=str(pair[0]),sku=str(pair[1]),date=str(stamp),cluster=query,
                expense_rub=str(value),**{k:str(v) if v is not None else None for k,v in counters.items()},
                avg_position=str(position) if position is not None and position>0 else None,
                ctr_percent=percent(clicks,counters['views']),
                cpc_rub=str(value/clicks) if clicks else None,cpo_rub=str(value/orders) if orders else None,
                drr_cluster=None))
    return dict(status='ok',rows=rows,unreturned_pairs=[list(p) for p in sorted(pairs-item_pairs)],
        summary=dict(expense_rub=str(expense),rows=len(rows),
        pairs_requested=len(pairs),pairs_returned=len(item_pairs)),
        warning='Reported search clusters are a subset of campaign statistics, not extra expenses. Missing views/revenue stay unknown; cluster DRR cannot be inferred from order counts.')


def identify_inactive(missing,metadata,flat,start):
    if not isinstance(flat.get('rows'),list) or not isinstance(metadata.get('adverts'),list):
        raise ValueError('Unverified fallback response')
    items={row['advertId']:row for row in metadata['adverts']}
    if len(items)!=len(metadata['adverts']) or set(items)-missing:
        raise ValueError('Unexpected campaign metadata identity')
    present={row['advertId'] for row in flat['rows']}
    if present-missing:raise ValueError('Unexpected fallback campaign statistics')
    inactive=[];evidence=[]
    for identifier in sorted(missing):
        row=items.get(identifier)
        if not row or identifier in present:continue
        timestamps=row.get('timestamps') or {};settings=row.get('settings') or {}
        if (row.get('status')!=11 or row.get('currency')!='RUB' or
            settings.get('paymentType') not in ('cpm','cpc') or not timestamps.get('updated') or
            not timestamps.get('created')):continue
        created=msk_date(timestamps['created']);updated=msk_date(timestamps['updated'])
        if not created<=updated<start:continue
        inactive.append(identifier)
        evidence.append(dict(campaign_id=identifier,updated=timestamps['updated'],
            basis='unchanged_pause_before_period_and_empty_v3_v4_statistics',
            classification='excluded_from_active_period_cohort; not a fabricated zero SKU row'))
    return dict(inactive=inactive,unresolved=sorted(missing-set(inactive)),evidence=evidence)
