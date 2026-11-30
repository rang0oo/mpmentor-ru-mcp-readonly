from datetime import date
import pytest
from readonly_mcp.valuation_inputs import BalanceEntry,ValuationBook,ProfitScenario
from readonly_mcp.valuation_analysis import analyze_book,profit_scenarios


def entry(id,category,amount):
    return dict(id=id,date='2026-11-22',category=category,amount=amount,evidence_id=id,description=id,allocation_note='only this cabinet')


def test_partial_balance_is_not_full_business_value():
    book=ValuationBook(entries=[BalanceEntry(**entry('bank','cash','100'))])
    result=analyze_book(book,date(2026,11,22))
    assert result['known_assets_rub']=='100'
    assert result['net_assets_rub'] is None
    assert result['categories']['liabilities']['amount'] is None


def test_complete_balance_and_inventory_condition_use_explicit_values():
    inventory=entry('stock','inventory','20');inventory.update(sku='123',owned=True,condition='damaged',units=2,unit_value='10')
    book=ValuationBook(entries=[BalanceEntry(**entry('bank','cash','100')),BalanceEntry(**inventory),BalanceEntry(**entry('debt','liabilities','30'))],complete_categories=['cash','inventory','receivables','other_assets','liabilities'],no_overlap_confirmed=True)
    result=analyze_book(book,date(2026,11,22))
    assert result['net_assets_rub']=='90'
    assert result['categories']['inventory']['amount']=='20'


def test_duplicates_wrong_date_and_foreign_inventory_blocked():
    row=entry('bank','cash','100')
    with pytest.raises(ValueError):ValuationBook(entries=[BalanceEntry(**row),BalanceEntry(**{**row,'id':'other','category':'receivables'})])
    with pytest.raises(ValueError):BalanceEntry(**{**entry('s','inventory','5'),'sku':'123','units':1,'unit_value':'5','condition':'standard','owned':False})
    with pytest.raises(ValueError):analyze_book(ValuationBook(entries=[BalanceEntry(**row)]),date(2026,11,21))


def test_scenario_requires_sufficient_nonoverlapping_confirmed_history():
    scenario=ProfitScenario(id='s',profit_snapshot_ids=[1],multiple_low='1',multiple_base='2',multiple_high='3',justification='User sensitivity assumptions',annualization_accepted=True)
    history=[dict(snapshot_id=1,date_from='2026-11-01',date_to='2026-11-22',profit='100',verified=True)]
    assert profit_scenarios([scenario],history,date(2026,11,22))[0]['values'] is None
    history=[dict(snapshot_id=1,date_from='2026-08-01',date_to='2026-11-22',profit='1140',verified=True)]
    result=profit_scenarios([scenario],history,date(2026,11,22))[0]
    assert result['values']['base']=='7300'
    history[0]['verified']=False
    assert profit_scenarios([scenario],history,date(2026,11,22))[0]['values'] is None


def test_dated_book_is_scoped_and_old_reports_are_immutable(monkeypatch,tmp_path):
    from readonly_mcp import business_valuation as module
    monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
    monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
    book=ValuationBook(entries=[BalanceEntry(**entry('bank','cash','100'))])
    with pytest.raises(ValueError):module.business_valuation('save_settings','wb',date(2026,11,22),book=book)
    module.business_valuation('save_settings','wb',date(2026,11,22),book=book,confirmed=True)
    before=module.business_valuation('assemble','wb',date(2026,11,22))
    module.business_valuation('save_settings','wb',date(2026,11,22),book=ValuationBook(),confirmed=True)
    assert module.business_valuation('saved','wb',date(2026,11,22))['view']==before['view']
    assert module.business_valuation('settings','ozon',date(2026,11,22))['book'] is None
    assert module.business_valuation('settings','wb',date(2026,11,21))['book'] is None


def test_stock_estimate_uses_exact_sku_cost_and_never_becomes_owned_asset(tmp_path):
    from types import SimpleNamespace
    from readonly_mcp.business_store import BusinessStore
    from readonly_mcp.business_valuation import stock_cost_candidate
    store=BusinessStore(tmp_path/'stock.sqlite3')
    store.save_settings('ozon','shop',costs=[dict(article='base',sku='123',amount='10',effective_from='2026-01-01')])
    bundle=SimpleNamespace(market='ozon',cabinet='shop',store=store,records={},stock_observed_to=lambda:'2026-11-25T12:00:00Z',stock=dict(quality={'primary_source_complete':True},rows=[dict(sku='123',scheme='fbo',available=2),dict(sku='456',scheme='fbo',available=1),dict(sku='123',scheme='fbs',available=99)]))
    result=stock_cost_candidate(bundle)
    assert result['known_subtotal_rub']=='20' and result['value_rub'] is None
    assert result['missing_cost_skus']==['456']
    assert len(result['products'])==2


def test_scenarios_refuse_overlapping_future_and_nonpositive_history():
    s=ProfitScenario(id='s',profit_snapshot_ids=[1,2],multiple_low='1',multiple_base='2',multiple_high='3',justification='Assumptions',annualization_accepted=True)
    a=dict(snapshot_id=1,date_from='2026-08-01',date_to='2026-09-30',profit='100',verified=True)
    b=dict(snapshot_id=2,date_from='2026-09-30',date_to='2026-11-22',profit='100',verified=True)
    assert profit_scenarios([s],[a,b],date(2026,11,22))[0]['values'] is None
    b.update(date_from='2026-10-01',profit='-200')
    assert profit_scenarios([s],[a,b],date(2026,11,22))[0]['values'] is None


def test_history_proof_rejects_bare_profit_and_foreign_cabinet(tmp_path):
    from readonly_mcp.business_store import BusinessStore
    from readonly_mcp.profit_inputs import profit_context
    from readonly_mcp.business_valuation import verified_history
    store=BusinessStore(tmp_path/'proof.sqlite3')
    ctx=profit_context('wb','shop',date(2026,11,1),date(2026,11,22),'business_profit_v1')
    identifier=store.save_snapshot(ctx,dict(summary={'profit':'100'},status='calculated'),complete=True)
    assert verified_history(store,'wb','shop',[identifier])[0]['verified'] is False
    assert verified_history(store,'wb','other',[identifier])==[]
