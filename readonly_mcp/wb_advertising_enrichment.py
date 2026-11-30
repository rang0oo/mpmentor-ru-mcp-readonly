"""WB Media, daily search clusters and evidence-based inactive-cohort checks."""
from readonly_mcp import collection
import asyncio
from datetime import timedelta
from decimal import Decimal
from readonly_mcp.wb_advertising_details import parse_media_stats,parse_clusters,identify_inactive,msk_date


async def collect_media(request,start,end,*,profile_currency):
    inventory=[];fragments=[];controls={};raw=[];issues=[]
    try:
        count=await request('wb_get_adv_count');expected=count['all']
        if type(expected) is not int or not 0<=expected<=2000:raise ValueError('Media inventory budget exceeded')
        for offset in range(0,expected,100):
            batch=await request('wb_get_adv_adverts',query=dict(limit=100,offset=offset))
            if not isinstance(batch,list):raise ValueError('Invalid media inventory page')
            inventory.extend(batch)
        if len(inventory)!=expected or len({r['advertId'] for r in inventory})!=expected:
            raise ValueError('Media inventory is incomplete or duplicated')
        relevant=[];excluded=[]
        for campaign in inventory:
            if ((campaign.get('endTime') and campaign['status']==7 and msk_date(campaign['endTime'])<start) or
                (campaign.get('createTime') and msk_date(campaign['createTime'])>end)):
                excluded.append(campaign['advertId'])
            else:relevant.append(campaign['advertId'])
        if len(relevant)>50:raise ValueError('Active media request budget exceeded')
        dates=[str(start+timedelta(days=i)) for i in range((end-start).days+1)]
        for identifier in relevant:
            try:
                result=await request('wb_post_adv_stats',body=[dict(id=identifier,dates=dates)])
                raw.append(dict(campaign_id=identifier,response=result))
                item=parse_media_stats(result,identifier,start,end,profile_currency=profile_currency)
                fragments.append(item);controls[item['campaign_id']]=item['expense_rub']
            except (ValueError,KeyError,TypeError,asyncio.TimeoutError) as error:
                issues.append(dict(campaign_id=identifier,error_type=type(error).__name__))
        return dict(complete=not issues,controls=controls,fragments=fragments,issues=issues,
                    campaigns_requested=len(relevant),campaigns_excluded=excluded,inventory=inventory,raw=raw)
    except (ValueError,KeyError,TypeError,asyncio.TimeoutError) as error:
        return dict(complete=False,controls=controls,fragments=fragments,
                    issues=[dict(error_type=type(error).__name__)],inventory=inventory,raw=raw)


async def collect_clusters(request,fragments,start,end,*,pause=6):
    parents={}
    for item in fragments:
        if item['scope']!='wb_fullstats':continue
        for row in item['products']:
            parents[(int(item['campaign_id']),int(row['sku']))]=Decimal(row['expense_rub'])
    pairs=sorted(parents);rows=[];responses=[];issues=[]
    if len(pairs)>2000:return dict(status='unavailable',rows=[],issues=['cluster_request_budget_exceeded'])
    for offset in range(0,len(pairs),100):
        if offset:await collection.sleep(pause)
        selected=set(pairs[offset:offset+100])
        try:
            payload=await request('wb_post_adv_normquery_stats_2',body=dict(
                **{'from':str(start),'to':str(end)},items=[dict(advertId=a,nmId=n) for a,n in sorted(selected)]))
            responses.append(payload)
            parsed=parse_clusters(payload,selected,start,end)
            rows.extend(parsed['rows'])
            if parsed['unreturned_pairs']:
                issues.append(dict(pairs=parsed['unreturned_pairs'],error_type='missing_pair_acknowledgement'))
        except (ValueError,KeyError,TypeError,asyncio.TimeoutError) as error:
            issues.append(dict(pairs=[list(p) for p in sorted(selected)],error_type=type(error).__name__))
    amounts={pair:Decimal(0) for pair in pairs}
    for row in rows:amounts[(int(row['campaign_id']),int(row['sku']))]+=Decimal(row['expense_rub'])
    coverage=[dict(campaign_id=str(a),sku=str(n),parent_expense_rub=str(parents[(a,n)]),
        reported_cluster_expense_rub=str(amounts[(a,n)]),outside_reported_clusters_rub=str(parents[(a,n)]-amounts[(a,n)])) for a,n in pairs]
    exceeds=[r for r in coverage if Decimal(r['outside_reported_clusters_rub'])<0]
    return dict(status='partial' if issues or exceeds else 'ok',rows=rows,coverage=coverage,issues=issues,
        summary=dict(rows=len(rows),pairs_requested=len(pairs),expense_rub=str(sum(amounts.values(),Decimal(0))),
            parents_exceeded=len(exceeds)),raw=responses,
        warning='Search-cluster statistics are a reported subset; do not add them to campaign expenses. Remainder is not automatically recommendation spend. Missing views/revenue cannot be inferred.')


async def resolve_missing(request,missing,paused,start,end,*,billed_ids,billing_verified,pause=20):
    inactive=[];evidence=[];raw=[]
    candidates=(missing & paused)-billed_ids if billing_verified else set()
    for offset in range(0,len(candidates),50):
        ids=set(sorted(candidates)[offset:offset+50]);joined=','.join(map(str,sorted(ids)))
        try:
            metadata=await request('wb_get_api_advert_v3_adverts',query=dict(advertIds=joined))
            await collection.sleep(pause)
            flat=await request('wb_get_api_advert_v4_fullstats',query=dict(advertIds=joined,beginDate=str(start),endDate=str(end)))
            raw.append(dict(ids=sorted(ids),metadata=metadata,flat=flat))
            result=identify_inactive(ids,metadata,flat,start)
            inactive.extend(result['inactive']);evidence.extend(result['evidence'])
        except (ValueError,KeyError,TypeError,asyncio.TimeoutError):continue
    return dict(inactive=sorted(inactive),unresolved=sorted(missing-set(inactive)),evidence=evidence,raw=raw)
