import asyncio,json
from datetime import date
from pathlib import Path
from readonly_mcp import profit_report as module
from readonly_mcp.profit_inputs import profit_context,save_profit_inputs,TaxAmount
from readonly_mcp.business_store import BusinessStore
from test_profit_analysis import fixture,settings

START=date(2026,11,16);END=date(2026,11,22)


def setup(monkeypatch,tmp_path):
    monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
    monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
    monkeypatch.setattr('readonly_mcp.profit_inputs.active_cabinet',lambda market:'shop')
    store=BusinessStore();settings(store)
    raw=store.save_snapshot(profit_context('wb','shop',START,END,'financial_expenses_raw_v1'),
        dict(rows=[dict(rrdId=1,reportId=100,reportType=1,nmId=10,vendorCode='a',quantity=2,rrDate='2026-11-16',sellerOperName='Продажа')]),complete=True)
    report=fixture();report['raw_snapshot_id']=raw
    store.save_snapshot(profit_context('wb','shop',START,END,'financial_expenses_v1'),report,complete=True)
    return store


def call(action='calculate',**kwargs):return asyncio.run(module.business_profit(action,'wb',START,END,**kwargs))


def test_calculate_reads_exact_raw_version_and_exports_without_network(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    async def forbidden(*args,**kwargs):raise AssertionError('Network forbidden')
    monkeypatch.setattr(module,'business_expenses',forbidden)
    save_profit_inputs('wb',START,END,expenses_complete=True,taxes_complete=True,
        taxes=[TaxAmount(id='income',kind='income',amount='16.50')])
    result=call();assert result['summary']['profit']=='93.50'
    assert result['status']=='calculated'
    assert 'cost_applications' not in result
    assert result['period_inputs']['taxes'][0]['id']=='income'
    saved=call('saved');assert saved['summary']==result['summary']
    exported=call('export');data=json.loads(Path(exported['path']).read_text())
    assert data['cost_applications'][0]['unit_cost']=='20'
    assert Path(exported['path']).stat().st_mode&0o777==0o600


def test_new_incomplete_calculation_does_not_replace_last_calculated_snapshot(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    save_profit_inputs('wb',START,END,expenses_complete=True,taxes_complete=True)
    assert call()['status']=='calculated'
    save_profit_inputs('wb',START,END)
    assert call()['status']=='needs_inputs'
    assert call('saved')['status']=='calculated'


def test_raw_from_other_cabinet_is_not_used_and_refresh_failure_does_not_reuse_stale_data(monkeypatch,tmp_path):
    store=setup(monkeypatch,tmp_path)
    async def unavailable(*args,**kwargs):return dict(status='unavailable')
    monkeypatch.setattr(module,'business_expenses',unavailable)
    assert call('refresh')['status']=='source_unavailable'
    context=profit_context('wb','shop',START,END,'financial_expenses_v1')
    payload=store.latest_snapshot(context)['payload'];payload['raw_snapshot_id']=999999
    store.save_snapshot(context,payload,complete=True)
    assert call()['status']=='source_unavailable'


def test_partial_refresh_cannot_fall_back_to_previous_reconciled_period(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    async def partial(*args,**kwargs):return dict(status='saved_partial_economics',summary={})
    monkeypatch.setattr(module,'business_expenses',partial)
    assert call('refresh')['status']=='source_unavailable'


def test_tax_recognition_date_is_optional_and_must_stay_in_period(monkeypatch,tmp_path):
    import pytest
    setup(monkeypatch,tmp_path)
    saved=save_profit_inputs('wb',START,END,taxes=[TaxAmount(id='tax',kind='income',amount='5',date=START)],taxes_complete=True)
    assert saved['inputs']['taxes'][0]['date']==str(START)
    with pytest.raises(ValueError):
        save_profit_inputs('wb',START,END,taxes=[TaxAmount(id='bad',kind='income',amount='5',date=date(2026,11,1))])


def test_public_gateway_accepts_chat_inputs_and_returns_complete_profit(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    monkeypatch.setattr('readonly_mcp.business_settings.active_cabinet',lambda market:'shop')
    from readonly_mcp.server import build
    gateway=build()
    async def run():
        await gateway.call_tool('save_business_settings',dict(market='wb',costs=[dict(article='a',sku='10',amount='25',effective_from='2026-01-01')]))
        await gateway.call_tool('save_profit_inputs',dict(market='wb',date_from=str(START),date_to=str(END),
            expenses=[dict(id='pack',date=str(START),amount='10',description='External packaging',sku='10')],
            taxes=[dict(id='tax',kind='income',amount='9',sku=None)],expenses_complete=True,taxes_complete=True))
        result=await gateway.call_tool('business_profit',dict(action='calculate',market='wb',date_from=str(START),date_to=str(END),allocation_method='by_revenue'))
        output=json.loads(result[0].text)
        assert output['summary']['profit']=='81' # 150 - 2*25 - 10 - 9
        assert output['by_sku']['10']['profit_after_shared']=='81.00'
        assert output['allocation']['estimated']
    asyncio.run(run())


def test_reviewed_import_flows_into_existing_native_profit_calculation(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    from readonly_mcp import business_import as importer
    monkeypatch.setattr(importer,'active_cabinet',lambda market:'shop')
    preview=importer.business_import('preview','wb',kind='costs',rows=[dict(article='a',sku='10',amount='25',effective_from='2026-01-01')])
    importer.business_import('commit','wb',preview_id=preview['preview_id'],confirmed=True)
    preview=importer.business_import('preview','wb',kind='expenses',date_from=START,date_to=END,
        rows=[dict(id='pack',date=str(START),amount='10',description='External packaging',sku='10')])
    importer.business_import('commit','wb',preview_id=preview['preview_id'],confirmed=True)
    result=call(include_details=True)
    assert result['summary']['sold_cogs']=='50'
    assert result['summary']['external_expenses'] is None
    assert result['period_inputs']['expenses'][0]['amount']=='10'
    assert result['period_inputs']['entry_method']=='reviewed_import'
    assert result['period_inputs']['source']=='user_chat'
    assert result['summary']['profit'] is None

    from readonly_mcp.profit_inputs import ExpenseInput
    save_profit_inputs('wb',START,END,expenses=[ExpenseInput.model_validate(result['period_inputs']['expenses'][0])],
        expenses_complete=True,taxes_complete=True)
    assert call()['summary']['profit']=='90'
