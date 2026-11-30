from datetime import date
import pytest
from readonly_mcp import profit_inputs as module
from readonly_mcp.business_settings import CostInput,save_business_settings
from readonly_mcp.business_store import BusinessStore


def setup(monkeypatch,tmp_path):
    monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
    monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
    monkeypatch.setattr('readonly_mcp.business_settings.active_cabinet',lambda market:'shop')


def test_cost_can_be_bound_to_exact_sku_and_keeps_effective_history(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    save_business_settings('ozon',costs=[CostInput(article='same',sku='123',amount='15',effective_from='2026-11-01')])
    save_business_settings('ozon',costs=[CostInput(article='same',sku='123',amount='20',effective_from='2026-11-20')])
    store=BusinessStore()
    assert store.settings('ozon','shop','2026-11-19')['costs']['same']['sku']=='123'
    assert store.settings('ozon','shop','2026-11-19')['costs']['same']['amount']=='15'
    assert store.settings('ozon','shop','2026-11-20')['costs']['same']['amount']=='20'


def test_period_inputs_replace_not_add_and_zero_requires_explicit_completeness(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    start=date(2026,11,16);end=date(2026,11,22)
    first=module.save_profit_inputs('wb',start,end,expenses=[module.ExpenseInput(id='rent',date=start,amount='100',description='Rent')])
    assert first['inputs']['expenses_complete'] is False
    second=module.save_profit_inputs('wb',start,end,expenses_complete=True,taxes_complete=True)
    assert second['inputs']['expenses']==[]
    assert second['inputs']['taxes']==[]
    assert second['inputs']['expenses_complete'] is True
    assert second['snapshot_id']!=first['snapshot_id']


def test_duplicate_and_outside_period_expenses_are_rejected(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    item=module.ExpenseInput(id='rent',date='2026-11-16',amount='100',description='Rent')
    with pytest.raises(ValueError,match='Duplicate'):
        module.save_profit_inputs('wb',date(2026,11,16),date(2026,11,22),expenses=[item,item])
    with pytest.raises(ValueError,match='period'):
        module.save_profit_inputs('wb',date(2026,11,17),date(2026,11,22),expenses=[item])
