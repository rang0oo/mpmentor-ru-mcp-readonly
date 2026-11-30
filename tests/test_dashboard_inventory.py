from datetime import date
from types import SimpleNamespace
from readonly_mcp.dashboard_inventory import inventory_view


def bundle(complete=True):
    return SimpleNamespace(market='wb',cabinet='shop',start=date(2026,11,16),end=date(2026,11,22),
        inventory={},records={},stock={'quality':{'primary_source_complete':complete},'rows':[
            dict(sku='1',scheme='fbw',available=14),dict(sku='1',scheme='fbs',available=99)]},
        stock_observed_to=lambda:'2026-11-25T12:00:00Z')


def test_calendar_cover_never_pools_fbs_or_invents_plan():
    result=inventory_view(bundle(),[dict(sku='1',article='item',ordered_units='7',ordered_amount='70',net_revenue='60',profit=None)])
    row=result['products'][0]
    assert row['available_primary']==14
    assert row['calendar_daily_orders']=='1'
    assert row['days_cover_at_observed_speed']=='14'
    assert row['plan']['recommended_units'] is None
    assert 'incoming_complete' in row['plan']['missing_inputs']
    assert result['abc_profit_status']=='unavailable_incomplete_profit'


def test_partial_primary_source_does_not_produce_cover():
    result=inventory_view(bundle(False),[dict(sku='1',ordered_units='7')])
    assert result['products'][0]['available_primary'] is None
    assert result['products'][0]['days_cover_at_observed_speed'] is None


def test_filters_do_not_reclassify_abc():
    rows=[dict(sku='1',ordered_units='7',net_revenue='90',profit=None),dict(sku='2',ordered_units='0',net_revenue='10',profit=None)]
    result=inventory_view(bundle(),rows,selected_skus={'2'})
    assert len(result['products'])==1
    assert result['products'][0]['abc_revenue']['abc']=='B'
    assert result['ranking_scope']=='whole_cabinet_before_filters'


def test_plan_uses_exact_saved_revision_and_keeps_discount_separate():
    b=bundle();b.market='ozon';b.stock['rows']=[dict(sku='1',scheme='fbo',available=14)]
    b.inventory={'planning_snapshot_id':42}
    b.rnp={'products':[dict(sku='1',identity={'status':'confirmed','kind':'standard'})]}
    settings=dict(daily_demand='2',lead_days=5,review_days=7,safety_days=0,pack_size=6,incoming=[],incoming_complete=True)
    class Store:
        def snapshot_by_id(self,identifier,ctx):
            assert identifier==42 and ctx['cabinet']=='shop' and ctx['market']=='ozon'
            return {'payload':{'settings':{'1':settings}}}
    b.store=Store()
    rows=[dict(sku='1',ordered_units='7')]
    assert inventory_view(b,rows)['products'][0]['plan']['recommended_units']==12
    b.rnp['products'][0]['identity']['kind']='discounted'
    assert inventory_view(b,rows)['products'][0]['plan']['recommended_units'] is None


def test_no_timestamp_or_partial_revenue_stays_unknown():
    b=bundle();b.stock_observed_to=lambda:None
    assert inventory_view(b,[])['status']=='unavailable'
    result=inventory_view(bundle(),[dict(sku='1',ordered_units=None,net_revenue=None)])
    assert result['abc_revenue_status']=='unavailable_incomplete_revenue'
    assert result['products'][0]['calendar_daily_orders'] is None
