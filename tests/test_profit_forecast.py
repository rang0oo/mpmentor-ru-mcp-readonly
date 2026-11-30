from decimal import Decimal
from test_profit_analysis import fixture,settings
from readonly_mcp.business_store import BusinessStore
from readonly_mcp.profit_analysis import calculate_profit


def test_missing_external_defaults_zero_and_returns_use_unit_cost_in_forecast(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    lines=[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale'),dict(line_id='r',sku='10',article='a',date='2026-11-17',quantity=1,kind='return')]
    report=calculate_profit(fixture(),lines,store,{})
    f=report['forecast']
    assert f['external_expenses']=='0' and f['recovered_return_cogs']=='20'
    assert f['profit_before_tax']=='130'
    assert f['tax']=='19.50' and f['profit']=='110.50'
    assert Decimal(f['margin_percent'])==Decimal('55.25')
    assert report['summary']['profit'] is None
    assert f['status']=='forecast' and f['warnings']


def test_entered_expenses_and_actual_return_override_defaults(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    lines=[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale'),dict(line_id='r',sku='10',article='a',date='2026-11-17',quantity=1,kind='return')]
    inputs={'expenses':[dict(id='pack',date='2026-11-16',amount='10',sku=None)],'returns':[dict(line_id='r',amount='3')]}
    f=calculate_profit(fixture(),lines,store,inputs)['forecast']
    assert f['external_expenses']=='10' and f['recovered_return_cogs']=='3'
    assert f['profit_before_tax']=='103' and f['tax']=='15.45'


def test_unknown_cost_or_tax_model_never_becomes_zero(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    lines=[dict(line_id='s',sku='404',article='unknown',date='2026-11-16',quantity=1,kind='sale')]
    assert calculate_profit(fixture(),lines,store,{})['forecast']['profit'] is None
    store.save_settings('wb','shop',tax=dict(regime='patent',vat_percent='0',effective_from='2026-01-01'))
    lines=[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')]
    assert calculate_profit(fixture(),lines,store,{})['forecast']['tax'] is None


def test_tax_forecast_follows_income_regime_and_keeps_loss_signed(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    store.save_settings('wb','shop',tax=dict(regime='income',rate_percent='6',vat_percent='0',effective_from='2026-01-01'))
    line=dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale')
    f=calculate_profit(fixture(),[line],store,{})['forecast']
    assert f['tax']=='12.00' and f['profit']=='98.00'
    store.save_settings('wb','shop',tax=dict(regime='income_minus_expenses',rate_percent='15',vat_percent='0',effective_from='2026-01-01'))
    f=calculate_profit(fixture(),[line],store,{'expenses':[dict(id='rent',date='2026-11-16',amount='500',sku=None)]})['forecast']
    assert f['tax']=='0.00' and f['profit']=='-390.00'


def test_partial_taxes_and_changing_settings_do_not_create_false_forecast(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    line=dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale')
    f=calculate_profit(fixture(),[line],store,{'taxes':[dict(id='part',kind='income',amount='2',sku=None)]})['forecast']
    assert f['profit'] is None
    store.save_settings('wb','shop',tax=dict(regime='income',rate_percent='6',vat_percent='0',effective_from='2026-11-20'))
    f=calculate_profit(fixture(),[line],store,{})['forecast']
    assert f['profit'] is None and 'changing_tax_settings' in f['missing_inputs']
