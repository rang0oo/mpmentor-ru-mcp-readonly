"""Read-only campaign drill-down. Query attribution never becomes realized sales."""
from copy import deepcopy
from readonly_mcp.expense_ledger import number,ZERO

FIELDS=('expense_rub','views','clicks','carts','attributed_orders','attributed_units','attributed_revenue_rub')


def totals(rows):
    result={}
    for key in FIELDS:
        values=[number(row[key]) if row.get(key) is not None else None for row in rows]
        result[key]=str(sum(values,ZERO)) if values and all(v is not None for v in values) else None
    return rates(result)


def rates(row):
    result=deepcopy(row)
    def ratio(a,b):
        return number(result[a])/number(result[b]) if result.get(a) is not None and result.get(b) is not None and number(result[b])>0 else None
    for name,a,b in [('ctr_percent','clicks','views'),('click_to_cart_percent','carts','clicks'),('click_to_order_percent','attributed_orders','clicks'),('cart_to_order_percent','attributed_orders','carts')]:
        value=ratio(a,b);result[name]=float(value*100) if value is not None else None
    for name,b in [('cpc_rub','clicks'),('cpo_rub','attributed_orders')]:
        value=ratio('expense_rub',b);result[name]=str(value) if value is not None else None
    return result


def campaign_details(ad,start,end):
    campaigns=deepcopy(ad.get('campaigns',[]));ids={str(c['campaign_id']) for c in campaigns}
    clusters=ad.get('cluster_analysis',{});grouped={};seen=set();invalid=False
    try:
        for row in clusters.get('rows',[]):
            key=(str(row['campaign_id']),str(row['sku']),row['cluster'],row['date'])
            if key[0] not in ids or not str(start)<=key[3]<=str(end) or key in seen or not isinstance(key[2],str) or not key[2].strip():raise ValueError('Invalid query identity/date')
            seen.add(key)
            for field in FIELDS:
                if row.get(field) is None:continue
                value=number(row[field])
                if field!='expense_rub' and (value<0 or (field!='attributed_revenue_rub' and value!=value.to_integral_value())):raise ValueError('Invalid counter')
            grouped.setdefault(key[:3],[]).append(deepcopy(row))
    except (KeyError,TypeError,ValueError,ArithmeticError):invalid=True;grouped={}
    for campaign in campaigns:
        identifier=str(campaign['campaign_id']);fragments=[f for f in ad.get('fragments',[]) if str(f['campaign_id'])==identifier]
        # Reconciliation requires unique fragments. Never pool overlapping scopes.
        fragment=fragments[0] if len(fragments)==1 else {}
        products=[rates(p) for p in fragment.get('products',[])]
        campaign.update(products=products,metrics=totals(products) if products else rates(fragment.get('metrics',{})),
            days=deepcopy(fragment.get('days',[])),queries=[],
            query_status='invalid' if invalid else clusters.get('status','not_loaded'),
            cluster_coverage=[deepcopy(r) for r in clusters.get('coverage',[]) if str(r.get('campaign_id'))==identifier],
            query_issues=deepcopy(clusters.get('issues',[])))
        for (cid,sku,query),rows in grouped.items():
            if cid!=identifier:continue
            value=totals(rows);value.update(sku=sku,cluster=query,days=sorted([rates(r) for r in rows],key=lambda r:r['date']),drr_cluster=None)
            campaign['queries'].append(value)
        campaign['queries'].sort(key=lambda r:(-number(r['expense_rub']),r['sku'],r['cluster']))
    return campaigns
