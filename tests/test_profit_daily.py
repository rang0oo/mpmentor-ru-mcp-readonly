from copy import deepcopy
from readonly_mcp.business_store import BusinessStore
from readonly_mcp.profit_analysis import calculate_profit
from test_profit_analysis import settings, inputs


def example(tmp_path):
    store = BusinessStore(tmp_path / 'business.sqlite3')
    settings(store)
    finance = dict(context=dict(market='wb', cabinet='shop', date_from='2026-11-16', date_to='2026-11-17'),
        summary=dict(signed_operations_total='150', final_marketplace_total='150', independent_reconciliation='matched', breakdown_complete=True,
            by_sku={'10':dict(signed_amount='180', by_category={'sales':'200','commission':'-20'})},
            unallocated=dict(signed_amount='-30',by_category={'storage':'-30'})),
        operations=[dict(operation_id='sale', date='2026-11-16', entries=[dict(category='sales',signed_amount='200',sku='10'),dict(category='commission',signed_amount='-20',sku='10')]),
            dict(operation_id='fee',date='2026-11-17',entries=[dict(category='storage',signed_amount='-30',sku=None)])])
    lines=[dict(line_id='sale:10',operation_id='sale',ledger_date='2026-11-16',sku='10',article='a',date='2026-11-15',quantity=2,kind='sale')]
    return store,finance,lines


def test_daily_cogs_use_sale_cost_date_but_financial_recognition_day(tmp_path):
    store,finance,lines=example(tmp_path)
    data=inputs();data['taxes_complete']=True
    result=calculate_profit(finance,lines,store,data)
    daily=result['daily']
    assert daily['status']=='reconciled'
    assert daily['days'][0]['sold_cogs']=='40'
    assert daily['days'][0]['profit']=='140'
    assert daily['days'][1]['profit']=='-30'
    assert daily['reconciliation']['profit']['matched'] is True
    assert result['summary']['gross_profit']=='160'


def test_undated_tax_stays_in_period_residual_and_is_not_spread(tmp_path):
    store,finance,lines=example(tmp_path)
    data=inputs();data.update(taxes_complete=True,taxes=[dict(id='tax',amount='16.50',kind='income',sku=None)])
    result=calculate_profit(finance,lines,store,data)
    assert result['summary']['profit']=='93.50'
    daily=result['daily']
    assert daily['undated']['taxes']=='16.50'
    assert all(row['profit'] is None for row in daily['days'])
    assert daily['reconciliation']['taxes']['matched']
    assert daily['days'][0]['profit_before_tax']=='140'


def test_dated_tax_and_external_expense_conserve_period(tmp_path):
    store,finance,lines=example(tmp_path)
    data=inputs();data.update(taxes_complete=True,
        taxes=[dict(id='tax',amount='10',kind='income',date='2026-11-17')],
        expenses=[dict(id='box',amount='5',date='2026-11-16',sku='10')])
    result=calculate_profit(finance,lines,store,data)
    assert result['daily']['days'][0]['profit']=='135'
    assert result['daily']['days'][1]['profit']=='-40'
    assert result['daily']['reconciliation']['profit']['matched']


def test_ledger_mismatch_and_duplicate_identity_block_daily_without_erasing_period(tmp_path):
    store,finance,lines=example(tmp_path)
    finance['operations'].append(deepcopy(finance['operations'][0]))
    result=calculate_profit(finance,lines,store,inputs())
    assert result['daily']['status']=='unavailable'
    assert result['daily']['days']==[]


def test_daily_tax_reserve_is_not_sum_of_positive_day_reserves(tmp_path):
    store,finance,lines=example(tmp_path)
    result=calculate_profit(finance,lines,store,inputs())
    assert result['summary']['estimated_tax']=='16.50'
    assert result['daily']['undated']['estimated_tax']=='16.50'
    assert all(row['estimated_profit'] is None for row in result['daily']['days'])


def test_operating_profit_requires_explicit_external_classification(tmp_path):
    store,finance,lines=example(tmp_path)
    data=inputs();data['expenses']=[dict(id='loan',amount='5',date='2026-11-16')]
    result=calculate_profit(finance,lines,store,data)
    assert result['summary']['operating_profit'] is None
    data['expenses'][0]['expense_type']='financial'
    result=calculate_profit(finance,lines,store,data)
    assert result['summary']['operating_profit']=='110'
    assert result['summary']['profit_before_tax']=='105'
