from readonly_mcp.profit_analysis import calculate_profit,trade_lines
from readonly_mcp.business_store import BusinessStore


def settings(store):
    store.save_settings('wb','shop',costs=[dict(article='a',sku='10',amount='20',effective_from='2026-01-01')],
        tax=dict(regime='income_minus_expenses',rate_percent='15',vat_percent='0',effective_from='2026-01-01'))


def fixture():
    return dict(context=dict(market='wb',cabinet='shop',date_from='2026-11-16',date_to='2026-11-22'),
        summary=dict(signed_operations_total='150',final_marketplace_total='150',independent_reconciliation='matched',breakdown_complete=True,
         by_sku={'10':dict(signed_amount='180',by_category={'sales':'200','commission':'-20'})},
         unallocated=dict(signed_amount='-30',by_category={'storage':'-30'})))


def inputs():return dict(expenses=[],returns=[],taxes=[],expenses_complete=True,return_recoveries_complete=True,taxes_complete=False)


def test_net_profit_preserves_shared_costs_and_never_uses_payout_as_tax_base(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    lines=[dict(line_id='sale',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale')]
    data=inputs();data['taxes']=[dict(id='tax',kind='income',amount='16.50',sku=None)];data['taxes_complete']=True
    result=calculate_profit(fixture(),lines,store,data)
    assert result['summary']['profit']=='93.50' # 150 - 40 - 16.50
    assert result['by_sku']['10']['direct_profit_before_shared']=='140'
    assert result['shared']['profit_effect']=='-46.50'
    assert result['summary']['conservation_verified']
    assert result['by_sku']['10']['profit_after_shared'] is None
    assert result['summary']['margin_percent']==46.75


def test_effective_cost_date_and_missing_tax_confirmation_are_visible(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    store.save_settings('wb','shop',costs=[dict(article='a',sku='10',amount='30',effective_from='2026-11-20')])
    lines=[dict(line_id='old',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale'),
           dict(line_id='new',sku='10',article='a',date='2026-11-20',quantity=1,kind='sale')]
    result=calculate_profit(fixture(),lines,store,inputs())
    assert result['summary']['sold_cogs']=='50'
    assert result['summary']['profit'] is None
    assert result['summary']['estimated_tax']=='15.00' # (150-50)*15%
    assert result['summary']['estimated_profit']=='85.00'
    assert 'tax_amount_confirmation' in result['missing_inputs']


def test_missing_cost_and_return_recovery_are_not_zero(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    lines=[dict(line_id='r',sku='10',article='a',date='2026-11-16',quantity=1,kind='return'),
           dict(line_id='unknown',sku='20',article='b',date='2026-11-16',quantity=1,kind='sale')]
    result=calculate_profit(fixture(),lines,store,inputs())
    assert result['summary']['profit'] is None
    assert result['summary']['sold_cogs'] is None
    assert result['summary']['recovered_return_cogs'] is None
    assert {q['kind'] for q in result['questions']} >= {'cost','return_recovery'}


def test_unreconciled_finances_block_all_final_profits(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    report=fixture();report['summary']['final_marketplace_total']=None
    result=calculate_profit(report,[],store,inputs())
    assert result['summary']['profit'] is None
    assert 'financial_reconciliation' in result['missing_inputs']


def test_wb_only_real_sales_have_cogs_and_returns_are_explicit():
    rows=[dict(rrdId=1,reportId=100,reportType=1,nmId=10,vendorCode='a',rrDate='2026-11-16',
        sellerOperName='Продажа',quantity=2),dict(rrdId=2,reportId=100,reportType=1,nmId=10,
        vendorCode='a',rrDate='2026-11-16',sellerOperName='Доставка',quantity=2)]
    result=trade_lines('wb',rows)
    assert len(result)==1
    assert result[0]['quantity']==2
    assert result[0]['line_id']=='100:1:1:10'


def test_explicit_allocation_conserves_profit_and_marks_sku_estimate(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    data=inputs();data['taxes_complete']=True
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale')],store,data,allocation_method='by_revenue')
    assert result['summary']['profit']=='110'
    assert result['by_sku']['10']['profit_after_shared']=='110.00'
    assert result['allocation']['estimated'] is True
    assert result['summary']['conservation_verified']


def test_recovered_cogs_is_actual_not_today_price_and_negative_tax_credit_is_preserved(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    data=inputs();data['returns']=[dict(line_id='refund',amount='7')];data['taxes_complete']=True
    data['taxes']=[dict(id='credit',kind='income',amount='-5',sku=None)]
    result=calculate_profit(fixture(),[dict(line_id='refund',sku='10',article='a',date='2026-11-16',quantity=1,kind='return')],store,data)
    assert result['summary']['recovered_return_cogs']=='7'
    assert result['summary']['profit']=='162'


def test_new_user_has_no_default_regime_or_costs(tmp_path):
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')],BusinessStore(tmp_path/'b.sqlite3'),inputs())
    assert result['summary']['profit'] is None
    assert result['summary']['estimated_profit'] is None
    assert 'tax_settings' in result['missing_inputs']
    assert result['by_sku']['10']['sold_cogs'] is None


def test_sales_without_quantity_coverage_cannot_report_zero_cogs(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    data=inputs();data['taxes_complete']=True
    result=calculate_profit(fixture(),[],store,data)
    assert result['summary']['profit'] is None
    assert 'trade_quantity_coverage' in result['missing_inputs']
    assert result['summary']['sold_cogs'] is None
    assert result['summary']['gross_profit'] is None


def test_income_reserve_uses_gross_sales_not_marketplace_net(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    store.save_settings('wb','shop',tax=dict(regime='income',rate_percent='6',vat_percent='0',effective_from='2026-01-01'))
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale')],store,inputs())
    assert result['summary']['estimated_tax']=='12.00' # 200*6%, never 150*6%
    assert result['summary']['estimated_profit']=='98.00'


def test_changed_tax_profile_and_nonzero_vat_do_not_create_false_reserve(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    lines=[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')]
    store.save_settings('wb','shop',tax=dict(regime='income_minus_expenses',rate_percent='10',vat_percent='0',effective_from='2026-11-20'))
    result=calculate_profit(fixture(),lines,store,inputs())
    assert result['summary']['estimated_tax'] is None
    store.save_settings('wb','shop',tax=dict(regime='income',rate_percent='6',vat_percent='5',effective_from='2026-01-01'))
    result=calculate_profit(fixture(),lines,store,inputs())
    assert result['summary']['estimated_tax'] is None


def test_ozon_multisku_quantities_do_not_include_item_fee_rows():
    from test_expense_ledger import accrual,money
    rows=[accrual(posting={'products':[dict(sku=10,quantity=2,commission=dict(sale_amount=money(100))),
         dict(sku=20,quantity=1,commission=dict(sale_amount=money(-20)))]}),
         accrual(2,item_fees={'fees':[dict(sku=10,quantity=2,fees=[])]})]
    lines=trade_lines('ozon',rows,{'10':'a','20':'b'})
    assert [(r['sku'],r['quantity'],r['kind']) for r in lines]==[('10',2,'sale'),('20',1,'return')]
    assert lines[0]['article']=='a'


def test_ambiguous_cost_binding_requires_answer_not_arbitrary_first_price(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    store.save_settings('wb','shop',costs=[dict(article='other',sku='10',amount='500',effective_from='2026-01-01')])
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')],store,inputs())
    assert result['summary']['sold_cogs'] is None
    assert 'costs' in result['missing_inputs']


def test_partial_tax_rows_are_not_discarded_in_estimate(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    data=inputs();data['taxes']=[dict(id='known',kind='other',amount='100',sku=None)]
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')],store,data)
    assert result['summary']['estimated_profit'] is None


def test_actual_tax_amount_supports_general_regime_without_invented_uniform_rate(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    store.save_settings('wb','shop',tax=dict(regime='general',effective_from='2026-01-01'))
    data=inputs();data['taxes']=[dict(id='vat',kind='vat',amount='12',sku=None)];data['taxes_complete']=True
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')],store,data)
    assert result['summary']['profit']=='118'


def test_complete_operational_data_produces_explicit_estimate_without_forcing_weekly_tax_payment(tmp_path):
    store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
    result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=2,kind='sale')],store,inputs())
    assert result['status']=='estimated'
    assert result['summary']['estimated_profit']=='93.50'
    assert result['summary']['profit'] is None


def test_discounted_sku_never_inherits_generic_parent_article_cost(tmp_path):
 from readonly_mcp.ozon_identity import IdentityRegistry,resolve_identities
 store=BusinessStore(tmp_path/'b.sqlite3')
 store.save_settings('ozon','shop',costs=[dict(article='a',amount='20',effective_from='2026-01-01')])
 records=resolve_identities(['10'],[dict(id=1,sku=20,offer_id='a',currency_code='RUB',is_discounted=False)],
  [dict(discounted_sku=10,sku=20)],'2026-11-25T10:00:00Z')
 IdentityRegistry(store,'shop').save(records)
 finance=fixture();finance['context']['market']='ozon'
 result=calculate_profit(finance,[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')],store,inputs())
 assert result['summary']['sold_cogs'] is None
 assert any(q['kind']=='cost' and q['sku']=='10' for q in result['questions'])


def test_profit_retains_exact_cost_and_tax_input_revisions(tmp_path):
 store=BusinessStore(tmp_path/'b.sqlite3');settings(store)
 result=calculate_profit(fixture(),[dict(line_id='s',sku='10',article='a',date='2026-11-16',quantity=1,kind='sale')],store,inputs())
 assert result['cost_applications'][0]['input_revision_id']>0
 assert result['tax_settings_by_date']['2026-11-16']['input_revision_id']>0
