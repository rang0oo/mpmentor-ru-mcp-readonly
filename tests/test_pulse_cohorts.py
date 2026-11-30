from datetime import date
import asyncio,pytest
from readonly_mcp.pulse_cohorts import fetch_postings,match_ozon_cohorts


def test_cursor_not_offset_and_repeated_cursor_is_rejected():
    calls=[]
    async def request(operation,body):
        calls.append(body)
        return dict(has_next=True,cursor='same',postings=[dict(posting_number=str(len(calls)),order_number='order',
            created_at='2026-10-01T01:00:00Z',status='delivered',products=[dict(sku=10,quantity=1)])])
    with pytest.raises(ValueError,match='cursor'):
        asyncio.run(fetch_postings(request,'ozon_fbo_list',date(2026,10,1),date(2026,10,7)))
    assert calls[1]['cursor']=='same'
    assert 'offset' not in calls[0]


def test_exact_order_sku_join_retains_returns_and_pending_not_as_failures():
    posts=[dict(order_number='order',posting_number='p1',cohort_date='2026-10-01',status='delivered',products=[dict(sku=10,quantity=3)]),
           dict(order_number='cancel',posting_number='p2',cohort_date='2026-10-01',status='cancelled',products=[dict(sku=10,quantity=1)])]
    accruals=[dict(accrual_id=1,unit_number='p1',date='2026-10-02',posting=dict(products=[dict(sku=10,quantity=2,commission=dict(sale_amount=dict(amount='200',currency='RUB')))])),
              dict(accrual_id=2,unit_number='p1',date='2026-10-03',posting=dict(products=[dict(sku=10,quantity=1,commission=dict(sale_amount=dict(amount='-100',currency='RUB')))]))]
    result=match_ozon_cohorts(posts,accruals)
    row=result['2026-10-01']['10']
    assert row['ordered_units']=='4'
    assert row['cohort_buyouts']=='1'
    assert row['cohort_cancellations']=='2' # cancelled+financial return
    assert row['cohort_pending']=='1'
    assert row['cohort_complete']


def test_overcounting_financial_quantities_blocks_cohort_instead_of_clamping():
    posts=[dict(order_number='a',posting_number='p',cohort_date='2026-10-01',status='delivered',products=[dict(sku=10,quantity=1)])]
    row=dict(accrual_id=1,unit_number='p',date='2026-10-02',posting=dict(products=[dict(sku=10,quantity=2,commission=dict(sale_amount=dict(amount='200',currency='RUB')))]))
    result=match_ozon_cohorts(posts,[row])['2026-10-01']['10']
    assert not result['cohort_complete']
    assert result['cohort_buyouts'] is None


def test_order_number_prefix_is_not_a_posting_identity():
    posts=[dict(order_number='a',posting_number='a-1',cohort_date='2026-10-01',status='delivered',products=[dict(sku=10,quantity=1)])]
    row=dict(accrual_id=1,unit_number='a',posting=dict(products=[dict(sku=10,quantity=1,commission=dict(sale_amount=dict(amount='200',currency='RUB')))]))
    result=match_ozon_cohorts(posts,[row])['2026-10-01']['10']
    assert result['cohort_buyouts']=='0'
    assert result['cohort_pending']=='1'


def test_zero_analytics_and_no_postings_confirm_zero_cohort_without_filling_missing_activity():
    from readonly_mcp.pulse_cohorts import attach_cohorts
    periods=[dict(date_from='2026-10-01',date_to='2026-10-07',rows={'10':dict(ordered_units='0'),'20':dict(ordered_units='1')})]
    attach_cohorts(periods,{})
    assert periods[0]['rows']['10']['cohort_buyouts']=='0'
    assert periods[0]['rows']['10']['cohort_complete']
    assert periods[0]['rows']['20']['cohort_buyouts'] is None
