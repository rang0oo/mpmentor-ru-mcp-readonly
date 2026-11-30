import asyncio
from datetime import date
import pytest
from readonly_mcp.expense_sources import fetch_wb, fetch_ozon


def test_wb_small_page_is_not_treated_as_complete_and_cursor_is_verified():
    calls=[]
    async def request(body):
        calls.append(body)
        if len(calls)==1:return {'ok':True,'status':200,'data':[{'rrdId':123}]}
        return {'ok':True,'status':204,'data':None}
    rows,meta=asyncio.run(fetch_wb(request,date(2026,11,22),date(2026,11,22),pause=0))
    assert len(rows)==1
    assert calls[1]['rrdId']==123
    assert meta['pagination_complete']
    assert calls[0]['period']=='daily'


def test_wb_error_or_repeated_cursor_never_completes():
    async def request(body):return {'ok':True,'data':[{'rrdId':123}]}
    with pytest.raises(ValueError):asyncio.run(fetch_wb(request,date(2026,11,22),date(2026,11,22),pause=0))
    async def denied(body):return {'ok':False,'error_type':'rate_limit'}
    with pytest.raises(ValueError):asyncio.run(fetch_wb(denied,date(2026,11,22),date(2026,11,22),pause=0))


def test_ozon_cursor_day_completeness_and_out_of_day_rejection():
    calls=[]
    async def request(body):
        calls.append(body)
        return {'ok':True,'data':{'accruals':[{'accrual_id':len(calls),'date':body['date']}],
                                'last_id':'next' if len(calls)==1 else ''}}
    rows,meta=asyncio.run(fetch_ozon(request,date(2026,11,21),date(2026,11,22)))
    assert len(rows)==3
    assert meta['pages']==3
    assert calls[1]['last_id']=='next'
    assert calls[2]['last_id']==''
    async def bad(body):return {'ok':True,'data':{'accruals':[{'date':'2025-01-01'}],'last_id':''}}
    with pytest.raises(ValueError):asyncio.run(fetch_ozon(bad,date(2026,11,22),date(2026,11,22)))


def test_ozon_control_fetches_only_missing_days_and_all_control_pages():
    from readonly_mcp.expense_sources import collect_control
    calls=[]
    async def request(operation,body):
        calls.append((operation,body))
        if operation=='ozon_get_financial':
            return dict(ok=True,data=dict(result=dict(page_count=1,cash_flows=[dict(currency_code="RUB")],details=[dict(period=dict(
                begin='2026-11-16',end='2026-11-22'))])))
        return dict(ok=True,data=dict(accruals=[dict(date=body['date'])],last_id=''))
    result=asyncio.run(collect_control('ozon',request,date(2026,11,20),date(2026,11,22),[]))
    assert result['date_from']=='2026-11-16'
    assert len(result['supplementary_rows'])==4
    assert [b['date'] for op,b in calls[1:]]==['2026-11-16','2026-11-17','2026-11-18','2026-11-19']
    assert calls[0][1]['with_details'] is True


def test_wb_controls_use_daily_reports_not_weekly_and_preserve_empty_204():
    from readonly_mcp.expense_sources import collect_control
    async def request(operation,body):
        assert operation=='wb_post_api_finance_sales_reports_list'
        assert body['period']=='daily'
        return dict(ok=True,status=204,data=None)
    result=asyncio.run(collect_control('wb',request,date(2026,11,22),date(2026,11,22),[],pause=0))
    assert result['reports']==[]
