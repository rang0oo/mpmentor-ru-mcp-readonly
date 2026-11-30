import asyncio
from datetime import date
import pytest
from readonly_mcp.pulse_sources import fetch_wb_periods,fetch_ozon_analytics


def test_wb_period_and_pagination_identity_are_checked():
    calls=[]
    async def request(operation,body):
        calls.append(body)
        rows=[] if body['offset'] else [dict(product=dict(nmId=10,vendorCode='a',title='A'),statistic={
            name:dict(period=body[field],openCount=20,cartCount=5,orderCount=4,orderSum=40,buyoutCount=2,buyoutSum=20,cancelCount=1,cancelSum=10)
            for name,field in [('selected','selectedPeriod'),('past','pastPeriod')]})]
        return dict(data=dict(products=rows,currency='RUB'))
    result=asyncio.run(fetch_wb_periods(request,date(2026,11,16),date(2026,11,22),history_periods=1))
    assert len(calls)==2
    assert result[0]['rows']['10']['ordered_units']=='4'
    assert result[1]['date_to']=='2026-11-15'
    assert result[0]['rows']['10']['cohort_buyouts']=='2'


def test_ozon_silently_missing_metrics_are_rejected_not_mislabelled():
    async def request(operation,body):
        return dict(result=dict(data=[dict(dimensions=[dict(id='10',name='A'),dict(id='2026-11-16')],metrics=[2,100])],totals=[2,100]))
    with pytest.raises(ValueError,match='metric'):
        asyncio.run(fetch_ozon_analytics(request,date(2026,11,16),date(2026,11,22),['ordered_units','revenue','hits_view_pdp']))


def test_ozon_duplicate_day_or_bad_totals_do_not_become_complete():
    calls=[]
    async def request(operation,body):
        calls.append(body)
        row=dict(dimensions=[dict(id='10',name='A'),dict(id='2026-11-16')],metrics=[2,100])
        return dict(result=dict(data=[row],totals=[2,100]))
    with pytest.raises(ValueError,match='Duplicate'):
        asyncio.run(fetch_ozon_analytics(request,date(2026,11,16),date(2026,11,22),['ordered_units','revenue']))


def test_monthly_ozon_keeps_current_and_previous_period_when_long_history_is_restricted(monkeypatch):
    from ozon_mcp import server
    from readonly_mcp.pulse_sources import collect_pulse
    async def response(spec,*,json_body):
        if spec.operation_id=='ozon_analytics_data':
            if json_body['date_from']<'2026-08-01':return dict(ok=False,error_type='forbidden')
            row=dict(dimensions=[dict(id='10',name='A'),dict(id=json_body['date_to'])],metrics=[0,0])
            return dict(ok=True,data=dict(result=dict(data=[] if json_body['offset'] else [row],totals=[0,0])))
        if spec.operation_id in ('ozon_fbo_list','ozon_fbs_list'):return dict(ok=True,data=dict(postings=[],cursor='',has_next=False))
        return dict(ok=True,data=dict(accruals=[],last_id=''))
    monkeypatch.setattr(server.client,'call_spec',response)
    result=asyncio.run(collect_pulse('ozon',date(2026,10,1),date(2026,10,31),4))
    assert len(result['periods'])==2
    assert not result['history_complete']
    assert result['periods'][0]['date_from']=='2026-10-01'


def test_empty_ozon_basic_metrics_are_zero_activity_not_schema_failure():
    async def request(*args):return dict(result=dict(data=[],totals=[]))
    assert asyncio.run(fetch_ozon_analytics(request,date(2026,11,16),date(2026,11,22),['ordered_units','revenue']))==[]


def test_ozon_malformed_date_is_not_accepted_by_lexical_range():
    async def request(*args):return dict(result=dict(data=[dict(dimensions=[dict(id='10',name='a'),dict(id='2026-11-16garbage')],metrics=[1,10])],totals=[1,10]))
    with pytest.raises(ValueError,match='date'):asyncio.run(fetch_ozon_analytics(request,date(2026,11,16),date(2026,11,22),['ordered_units','revenue']))
