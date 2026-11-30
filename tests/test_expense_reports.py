import asyncio
from datetime import date
from pathlib import Path
import json
from readonly_mcp import expense_reports as module


def setup(monkeypatch,tmp_path):
    monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
    monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
    async def collect(*args):
        return [dict(accrual_id=1,date='2026-11-22',total_amount={'amount':'-10','currency':'RUB'},
                    non_item_fee={'type_id':1,'accrued':{'amount':'-10','currency':'RUB'}})],{1:'Acquiring'},dict(pagination_complete=True,pages=1)
    monkeypatch.setattr(module,'collect_expenses',collect)


def call(action='refresh',**kwargs):
    return asyncio.run(module.business_expenses(action,'ozon',date(2026,11,22),date(2026,11,22),**kwargs))


def test_refresh_preserves_raw_reference_and_saved_export_never_fetch(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    result=call()
    assert result['summary']['signed_operations_total']=='-10'
    assert result['summary']['unallocated']['signed_amount']=='-10'
    assert 'operations' not in result
    assert result['raw_snapshot_id']
    async def forbidden(*args): raise AssertionError('Unexpected network call')
    monkeypatch.setattr(module,'collect_expenses',forbidden)
    saved=call('saved',include_operations=True)
    assert len(saved['operations'])==1
    exported=call('export')
    assert json.loads(Path(exported['path']).read_text())['summary']['signed_operations_total']=='-10'
    assert Path(exported['path']).stat().st_mode&0o777==0o600


def test_failed_refresh_does_not_replace_last_complete(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);call()
    async def failed(*args): raise ValueError('Source budget reached')
    monkeypatch.setattr(module,'collect_expenses',failed)
    assert call()['status']=='unavailable'
    assert call('saved')['summary']['signed_operations_total']=='-10'


def test_outside_period_or_cabinet_switch_is_not_saved(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    original=module.collect_expenses
    async def outside(*args):
        rows,types,meta=await original(*args);rows[0]['date']='2026-11-21';return rows,types,meta
    monkeypatch.setattr(module,'collect_expenses',outside)
    assert call()['status']=='unavailable'
    assert call('saved')['status']=='not_saved'
    monkeypatch.setattr(module,'collect_expenses',original)
    cabinets=iter(['shop','other'])
    monkeypatch.setattr(module,'active_cabinet',lambda market:next(cabinets))
    assert call()['status']=='unavailable'


def test_classification_unknown_is_saved_but_explicitly_incomplete(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    original=module.collect_expenses
    async def unknown(*args):
        rows,types,meta=await original(*args);return rows,{},meta
    monkeypatch.setattr(module,'collect_expenses',unknown)
    result=call()
    assert result['pagination_complete']
    assert not result['summary']['breakdown_complete']
    assert result['status']=='saved_partial_economics'


def test_raw_source_survives_unknown_required_schema_but_normalized_copy_is_not_replaced(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);call()
    original=module.collect_expenses
    async def malformed(*args):
        rows,types,meta=await original(*args);rows[0]['total_amount']=None;return rows,types,meta
    monkeypatch.setattr(module,'collect_expenses',malformed)
    failed=call()
    assert failed['status']=='unavailable'
    assert failed['raw_snapshot_id']
    assert call('saved')['summary']['signed_operations_total']=='-10'


def test_reconciled_report_promotes_final_net_accrual_total_but_never_profit(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    original=module.collect_expenses
    async def matched(*args):
        rows,types,meta=await original(*args)
        meta['control']={'status':'available','date_from':'2026-11-22','date_to':'2026-11-22',
            'details':[dict(period=dict(begin='2026-11-22',end='2026-11-22'),begin_balance_amount=20,
            end_balance_amount=5,payments=[dict(payment=-5,currency_code='RUB')],loan=0,invoice_transfer=0)],
            'supplementary_rows':[]}
        return rows,types,meta
    monkeypatch.setattr(module,'collect_expenses',matched)
    result=call()
    assert result['summary']['independent_reconciliation']=='matched'
    assert result['summary']['final_marketplace_total']=='-10'
    assert result['summary']['profit'] is None
    assert result['status']=='saved_reconciled'


def test_mismatched_refresh_cannot_replace_last_reconciled_copy(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    original=module.collect_expenses
    async def collect(*args):
        rows,types,meta=await original(*args)
        meta['control']=dict(status='available',date_from='2026-11-22',date_to='2026-11-22',supplementary_rows=[],
            details=[dict(period=dict(begin='2026-11-22',end='2026-11-22'),begin_balance_amount=10,
                end_balance_amount=0,payments=[],loan=0,invoice_transfer=0)])
        return rows,types,meta
    monkeypatch.setattr(module,'collect_expenses',collect)
    assert call()['status']=='saved_reconciled'
    monkeypatch.setattr(module,'collect_expenses',original)
    assert call()['status']=='saved_partial_economics'
    assert call('saved')['status']=='saved_reconciled'
