from datetime import date
from types import SimpleNamespace
from readonly_mcp.dashboard_details import advertising_view


def bundle():
    def row(day,sku='10',clicks='4',views=None):
        return dict(campaign_id='1',sku=sku,date=day,cluster='игрушки',expense_rub='8',clicks=clicks,carts='2',attributed_orders='1',attributed_units='1',views=views,avg_position='5',drr_cluster=None)
    return SimpleNamespace(start=date(2026,11,16),end=date(2026,11,22),records={'ad_raw':({'id':7}, {})},
        ad={'summary':{'control_complete':True,'control_reconciliation_complete':True},
            'campaigns':[dict(campaign_id='1',control_expense_rub='30',scope='wb_fullstats')],
            'fragments':[dict(campaign_id='1',scope='wb_fullstats',expense_rub='30',products=[dict(sku='10',expense_rub='30',views='100',clicks='10',carts='4',attributed_orders='3',attributed_units='3')],days=[])],
            'cluster_analysis':dict(status='ok',coverage=[dict(campaign_id='1',sku='10',reported_cluster_expense_rub='16',outside_reported_clusters_rub='14')],rows=[row('2026-11-16'),row('2026-11-17',clicks='6')])})


def test_campaign_query_funnel_aggregates_counts_then_rates_without_filling_unknowns():
    result=advertising_view(bundle());c=result['campaigns'][0]
    assert c['metrics']['clicks']=='10'
    assert len(c['queries'])==1
    q=c['queries'][0]
    assert q['expense_rub']=='16' and q['clicks']=='10' and q['carts']=='4'
    assert q['click_to_cart_percent']==40 and q['click_to_order_percent']==20
    assert q['cpc_rub']=='1.6' and q['cpo_rub']=='8'
    assert q['views'] is None and q['ctr_percent'] is None and q['drr_cluster'] is None
    assert len(q['days'])==2 and c['cluster_coverage'][0]['outside_reported_clusters_rub']=='14'
    assert result['campaigns'][0]['control_expense_rub']=='30'


def test_same_query_different_sku_stays_separate_and_zero_clicks_have_no_conversion():
    b=bundle();r=dict(b.ad['cluster_analysis']['rows'][0],sku='20',clicks='0',carts='0',attributed_orders='0');b.ad['cluster_analysis']['rows'].append(r)
    queries=advertising_view(b)['campaigns'][0]['queries'];assert len(queries)==2
    q=next(r for r in queries if r['sku']=='20');assert q['click_to_order_percent'] is None and q['cpc_rub'] is None


def test_foreign_campaign_or_out_of_period_clusters_are_not_displayed():
    b=bundle();b.ad['cluster_analysis']['rows'][0]['date']='2026-11-23'
    c=advertising_view(b)['campaigns'][0]
    assert c['queries']==[] and c['query_status']=='invalid'
    b=bundle();b.ad['cluster_analysis']['rows'][0]['campaign_id']='foreign'
    assert advertising_view(b)['campaigns'][0]['query_status']=='invalid'


def test_ozon_campaign_products_remain_within_campaign_and_unknown_queries_not_zero():
    b=bundle();b.ad.pop('cluster_analysis');b.ad['campaigns'][0]['scope']='ozon_cpc';b.ad['fragments'][0]['scope']='ozon_cpc'
    c=advertising_view(b)['campaigns'][0]
    assert c['products'][0]['sku']=='10' and c['queries']==[] and c['query_status']=='not_loaded'


def test_partial_counter_never_becomes_zero_or_partial_known_total():
    b=bundle();b.ad['cluster_analysis']['rows'][0]['carts']=None
    q=advertising_view(b)['campaigns'][0]['queries'][0]
    assert q['carts'] is None and q['click_to_cart_percent'] is None
    assert q['clicks']=='10' and q['attributed_orders']=='2'


def test_query_campaign_isolation_and_deepcopy():
    b=bundle();b.ad['campaigns'].append(dict(campaign_id='2',control_expense_rub='8'))
    b.ad['cluster_analysis']['rows'].append(dict(b.ad['cluster_analysis']['rows'][0],campaign_id='2'))
    result=advertising_view(b)
    assert result['campaigns'][0]['queries'][0]['expense_rub']=='16'
    assert result['campaigns'][1]['queries'][0]['expense_rub']=='8'
    result['campaigns'][0]['queries'][0]['days'][0]['expense_rub']='999'
    assert b.ad['cluster_analysis']['rows'][0]['expense_rub']=='8'


def test_duplicate_query_day_is_rejected_instead_of_double_counting():
    b=bundle();b.ad['cluster_analysis']['rows'].append(dict(b.ad['cluster_analysis']['rows'][0]))
    assert advertising_view(b)['campaigns'][0]['query_status']=='invalid'
