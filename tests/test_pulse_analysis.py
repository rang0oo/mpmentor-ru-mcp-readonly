from datetime import date,timedelta
from decimal import Decimal
from readonly_mcp.pulse_analysis import analyze_history


def history(values):
    end=date(2026,11,22);rows=[]
    for i,value in enumerate(values):
        stop=end-timedelta(days=7*i)
        rows.append(dict(date_from=str(stop-timedelta(days=6)),date_to=str(stop),complete=True,cohort_basis='order_date',
            rows={'10':dict(ordered_units=str(value),ordered_rub=str(value*10),opens=str(value*3),carts=str(value*2),
              cohort_buyouts=str(value*8//10),cohort_cancellations=str(value-value*8//10),cohort_complete=True)}))
    return rows


def test_backtest_uses_only_periods_before_target_and_reports_error():
    result=analyze_history(history([100,10,20,30,40,50,60,70,80,90,100]),date(2026,11,25))
    row=result['products']['10']
    assert Decimal(row['forecast']['ordered_units'])==40
    assert Decimal(row['backtest']['prediction_units'])==25
    assert row['backtest']['actual_units']=='100'
    assert result['backtest']['wape_percent']==75.0
    assert Decimal(row['forecast']['training_units'][0])==100
    assert row['forecast']['date_from']=='2026-11-25'


def test_unresolved_current_cohort_does_not_become_low_historical_buyout_rate():
    data=history([100]*11);data[0]['rows']['10'].update(cohort_buyouts='30',cohort_cancellations='10')
    row=analyze_history(data,date(2026,11,25))['products']['10']
    assert row['funnel']['pending_units']=='60'
    assert row['funnel']['buyout_share_of_orders_percent']==30.0
    assert row['funnel']['buyout_resolved_percent']==75.0
    assert row['forecast']['mature_buyout_percent']==80.0
    assert Decimal(row['forecast']['current_cohort_expected_buyouts'])==78


def test_noncohort_calendar_sales_cannot_calibrate_buyout_prediction():
    data=history([100]*11)
    for p in data:
        p['cohort_basis']='not_available'
        p['rows']['10'].update(cohort_buyouts=None,cohort_cancellations=None,cohort_complete=False)
    row=analyze_history(data,date(2026,11,25))['products']['10']
    assert row['forecast']['buyout_units'] is None
    assert row['forecast']['ordered_units']=='100'


def test_conversion_uses_ratio_of_sums_and_does_not_average_percentages():
    data=history([100]*11)
    data[0]['rows']['20']=dict(ordered_units='1',ordered_rub='10',opens='1',carts='1',cohort_complete=False)
    result=analyze_history(data,date(2026,11,25))
    assert result['summary']['cart_to_order_percent']==50.25
    assert result['summary']['cohort_buyouts'] is None


def test_report_merges_exact_sku_and_keeps_ads_out_of_financial_profit():
    from readonly_mcp.pulse_analysis import compose_pulse
    context=dict(market='wb',cabinet='shop',date_from='2026-11-16',date_to='2026-11-22',currency='RUB')
    ads=dict(context=context,summary=dict(expense_rub='20',control_reconciliation_complete=True,allocation_complete=False),
        products=[dict(sku='10',expense_rub=None,direct_expense_rub='15',metrics_by_scope={})])
    profit=dict(context=context,status='calculated',summary=dict(profit='123'),by_sku={'10':dict(revenue='500',profit_after_shared='123')},questions=[],trade_lines=[])
    result=compose_pulse(context,dict(periods=history([100]*11),funnel_status='available',cohort_status='native_order_cohort'),ads,profit,date(2026,11,25))
    assert result['summary']['profit']=='123'
    assert result['summary']['drr_in_orders_percent']==2.0
    assert result['products'][0]['advertising']['drr_in_orders_percent'] is None
    assert result['products'][0]['advertising']['drr_direct_in_orders_percent']==1.5
    assert result['products'][0]['organic_ordered_units'] is None


def test_other_cabinet_cannot_be_silently_joined():
    import pytest
    from readonly_mcp.pulse_analysis import compose_pulse
    context=dict(market='wb',cabinet='shop',date_from='2026-11-16',date_to='2026-11-22',currency='RUB')
    with pytest.raises(ValueError,match='context'):
        compose_pulse(context,dict(periods=history([100]*11)),dict(context={**context,'cabinet':'other'}),{},date(2026,11,25))


def test_empty_restricted_funnel_does_not_fabricate_zero_visits():
    periods=history([0]*5)
    for period in periods:period['rows']={};period['cohort_basis']='posting_date'
    result=analyze_history(periods,date(2026,11,25))
    assert result['summary']['ordered_units']=='0'
    assert result['summary']['opens'] is None


def test_component_residual_is_not_labelled_as_shared_advertising_cost():
 from readonly_mcp.pulse_analysis import compose_pulse
 from datetime import date
 context=dict(market='wb',cabinet='shop',date_from='2026-11-16',date_to='2026-11-22',currency='RUB')
 source=dict(periods=history([100]*11),funnel_status='available')
 ads=dict(context=context,summary=dict(expense_rub='20',allocated_expense_rub='20.02',
     confirmed_shared_expense_rub='0',unallocated_expense_rub='-0.02',reported_component_difference_rub='-0.02',
     reported_component_difference_absolute_rub='0.02',source_hierarchy_difference_count=2,
     control_reconciliation_complete=True,allocation_complete=False,sku_detail_reconciliation_complete=False),products=[])
 report=compose_pulse(context,source,ads,dict(context=context),date(2026,11,25))
 assert report['shared_advertising_rub']=='0'
 assert report['unallocated_advertising_rub']=='-0.02'
 assert report['advertising_component_difference_rub']=='-0.02'
 assert report['quality']['advertising_reconciled'] is True
 assert report['quality']['advertising_detail_reconciled'] is False
