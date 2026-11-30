import asyncio
from datetime import date
from decimal import Decimal
import pytest
from readonly_mcp.daily_orders import attach_wb_daily, checked_daily


def test_wb_daily_fetches_one_day_windows_and_keeps_exact_dates():
    calls=[]
    async def request(operation,body):
        calls.append(body)
        products=[] if body['offset'] else [dict(product={'nmId':10,'title':'A'},statistic={
            name:dict(period=body[field],openCount=1,cartCount=1,orderCount=1,orderSum=10,buyoutCount=1,buyoutSum=10,cancelCount=0)
            for name,field in [('selected','selectedPeriod'),('past','pastPeriod')]})]
        return {'data':{'currency':'RUB','products':products}}
    period=dict(date_from='2026-11-16',date_to='2026-11-17',rows={'10':{'ordered_units':'2','ordered_rub':'20'}},complete=True)
    asyncio.run(attach_wb_daily(request,period))
    assert len(period['daily'])==2
    assert checked_daily(period)['status']=='matched'
    assert all(b['selectedPeriod']['start']==b['selectedPeriod']['end'] for b in calls)


def test_daily_mismatch_duplicates_and_gaps_do_not_become_confirmed():
    p=dict(date_from='2026-11-16',date_to='2026-11-16',rows={'10':{'ordered_units':'2','ordered_rub':'20'}},complete=True,
        daily=[{'sku':'10','date':'2026-11-16','ordered_units':'1','revenue':'10'}])
    assert checked_daily(p)['status']=='mismatch'
    p['daily']*=2
    assert checked_daily(p)['status']=='invalid'


def test_equal_units_with_opposite_money_residuals_are_not_silently_matched():
    p=dict(date_from='2026-11-16',date_to='2026-11-16',complete=True,
        rows={'10':{'ordered_units':'1','ordered_rub':'10'},'20':{'ordered_units':'1','ordered_rub':'10'}},
        daily=[dict(sku='10',date='2026-11-16',ordered_units='1',revenue='11'),dict(sku='20',date='2026-11-16',ordered_units='1',revenue='9')])
    result=checked_daily(p)
    assert result['status']=='money_difference' and result['amount_delta']=='0'
    assert result['amount_absolute_delta']=='2' and len(result['differences'])==2
