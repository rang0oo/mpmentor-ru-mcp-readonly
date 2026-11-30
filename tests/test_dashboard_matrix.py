from readonly_mcp.dashboard_matrix import product_matrix
from readonly_mcp.dashboard_contract import MetricFilters
from readonly_mcp.dashboard_sources import NativeBundle
from test_dashboard_adapter import fixture,START,END


def test_daily_matrix_does_not_distribute_period_orders_or_profit(tmp_path):
    store,components,_=fixture(tmp_path)
    bundle=NativeBundle(store,'ozon','shop',START,END,components,'current')
    matrix=product_matrix(bundle,[{'sku':'10','article':'a'}],MetricFilters())
    assert len(matrix['dates'])==7
    row=matrix['products'][0]
    assert row['period']['ordered_amount']=='200'
    assert all(d['ordered_amount'] is None and d['profit'] is None for d in row['days'])
    assert matrix['date_basis']=='accrual_date'


def test_unverified_daily_financial_source_never_produces_zero_cells(tmp_path):
    store,components,_=fixture(tmp_path)
    bundle=NativeBundle(store,'ozon','other',START,END,components,'current')
    result=product_matrix(bundle,[{'sku':'10'}],MetricFilters())
    assert all(d['revenue'] is None for d in result['products'][0]['days'])


def test_saved_native_order_days_and_prices_require_matching_unit_coverage(tmp_path):
    store,components,_=fixture(tmp_path)
    bundle=NativeBundle(store,'ozon','shop',START,END,components,'current')
    period=bundle.current_history();bundle.market='wb'
    period['daily']=[dict(sku='10',date=str(START),ordered_units='2',revenue='200')]
    period['order_prices']={'status':'collected','days':[dict(sku='10',date=str(START),price_sample_units=2,spp_percent='25',order_price_before_spp='100',order_customer_price='75')]}
    result=product_matrix(bundle,[{'sku':'10'}],MetricFilters())
    assert result['order_days_status']=='matched'
    assert result['products'][0]['days'][0]['ordered_amount']=='200'
    assert result['products'][0]['days'][0]['spp_percent']=='25'
    period['daily'][0]['revenue']='199'
    revised=product_matrix(bundle,[{'sku':'10'}],MetricFilters())
    assert revised['order_days_status']=='money_difference'
    assert revised['products'][0]['days'][0]['average_order_unit_price']=='99.5'
    assert revised['products'][0]['period']['average_order_unit_price']=='100'
    period['order_prices']['days'][0]['price_sample_units']=1
    assert product_matrix(bundle,[{'sku':'10'}],MetricFilters())['products'][0]['days'][0]['spp_percent'] is None


def test_product_day_finances_and_costs_conserve_without_absorbing_common_fees(tmp_path):
    from datetime import date
    from types import SimpleNamespace
    from test_profit_daily import example
    from test_profit_analysis import inputs
    from readonly_mcp.profit_analysis import calculate_profit
    store,finance,lines=example(tmp_path)
    data=inputs();data['taxes_complete']=True
    profit=calculate_profit(finance,lines,store,data)
    profit.update(trade_lines=lines,period_inputs=data)
    bundle=SimpleNamespace(start=date(2026,11,16),end=date(2026,11,17),market='wb',
        profit=profit,finance=finance,stock={},records={'finance':({'id':7},{}),'funnel':({'id':8},{})},
        finance_complete=lambda:True,stock_observed_to=lambda:None,
        current_history=lambda:{'complete':True,'rows':{'10':{'ordered_rub':'200'}}},
        _profit_evidence={'checks':{'costs_complete':'passed','return_recovery_complete':'passed'},'profit_ok':True})
    result=product_matrix(bundle,[{'sku':'10'}],MetricFilters())
    row=result['products'][0]
    assert [d['revenue'] for d in row['days']]==['200','0']
    assert [d['sold_cogs'] for d in row['days']]==['40','0']
    assert row['period']['revenue']=='200' and row['period']['sold_cogs']=='40'
    assert all(d['advertising'] is None for d in row['days']) # No classified financial advertising bridge.
    assert all(d['profit'] is None for d in row['days']) # -30 shared storage stays at company scope.
