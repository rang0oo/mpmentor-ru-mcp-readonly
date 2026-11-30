from datetime import date
import pytest
from readonly_mcp import business_import as module
from readonly_mcp.business_store import BusinessStore


@pytest.fixture
def local(monkeypatch,tmp_path):
    monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
    monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
    return BusinessStore()


def test_preview_is_not_application_and_commit_is_idempotent(local):
    rows=[dict(article='a',sku='123',amount='12,50',effective_from='2026-01-01')]
    p=module.business_import('preview','wb',kind='costs',rows=rows)
    assert p['status']=='ready_for_review'
    assert local.settings_history('wb','shop')['revision_count']==0
    with pytest.raises(ValueError,match='confirmed'):module.business_import('commit','wb',preview_id=p['preview_id'])
    first=module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    second=module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    assert first==second
    assert local.settings('wb','shop','2026-01-02')['costs']['a']['amount']=='12.50'
    assert local.settings_history('wb','shop')['revision_count']==1


def test_invalid_batch_and_duplicates_never_stage(local):
    row=dict(article='a',sku='123',amount='-5',effective_from='2026-01-01')
    result=module.business_import('preview','wb',kind='costs',rows=[row])
    assert result['status']=='invalid' and 'preview_id' not in result
    row['amount']='5'
    result=module.business_import('preview','wb',kind='costs',rows=[row,row])
    assert result['status']=='invalid'


def test_stale_preview_and_foreign_market_rejected(local):
    p=module.business_import('preview','wb',kind='costs',rows=[dict(article='a',sku='123',amount='5',effective_from='2026-01-01')])
    with pytest.raises(ValueError):module.business_import('commit','ozon',preview_id=p['preview_id'],confirmed=True)
    local.save_settings('wb','shop',costs=[dict(article='b',amount='7',effective_from='2026-01-01')])
    with pytest.raises(ValueError,match='changed'):module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)


def test_expense_import_preserves_other_lists_and_resets_completeness(local):
    from readonly_mcp.profit_inputs import profit_context
    start=date(2026,11,16);end=date(2026,11,22)
    ctx=profit_context('wb','shop',start,end,'profit_inputs_v1')
    local.save_snapshot(ctx,dict(expenses=[],returns=[dict(line_id='return1',amount='4')],taxes=[dict(id='tax1',kind='income',amount='10')],expenses_complete=True,taxes_complete=True),complete=True)
    p=module.business_import('preview','wb',kind='expenses',date_from=start,date_to=end,rows=[dict(id='rent',date='2026-11-17',amount='100',description='Rent')])
    assert p['status']=='ready_for_review'
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    saved=local.latest_snapshot(ctx)['payload']
    assert saved['returns'][0]['line_id']=='return1' and saved['taxes'][0]['id']=='tax1'
    assert saved['expenses_complete'] is False and saved['taxes_complete'] is True


def test_planning_does_not_invent_empty_incoming(local):
    p=module.business_import('preview','wb',kind='planning',rows=[dict(sku='123',lead_days='10',pack_size='6')])
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    from readonly_mcp.inventory_settings import load_planning
    values=load_planning(local,'wb','shop')['123']
    assert values['lead_days']==10 and 'incoming' not in values


def test_new_preview_of_identical_cost_file_does_not_add_revisions(local):
    rows=[dict(article='a',sku='123',amount='5',effective_from='2026-01-01')]
    p=module.business_import('preview','wb',kind='costs',rows=rows)
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    p=module.business_import('preview','wb',kind='costs',rows=rows)
    assert p['change_counts']['unchanged']==1
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    assert local.settings_history('wb','shop')['revision_count']==1


def test_failure_rolls_back_entire_batch_and_audit(local,monkeypatch):
    rows=[dict(article='a',sku='123',amount='5',effective_from='2026-01-01')]
    p=module.business_import('preview','wb',kind='costs',rows=rows)
    def fail(store,market,cabinet,preview):
        store.save_settings(market,cabinet,costs=rows)
        raise ValueError('simulated disk failure')
    monkeypatch.setattr(module,'apply',fail)
    with pytest.raises(ValueError):module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    assert local.settings_history('wb','shop')['revision_count']==0
    assert module.business_import('history','wb')['revisions']==[]


def test_tax_requires_real_values_and_history_is_local(local):
    rows=[dict(regime='income_minus_expenses',rate_percent='15',vat_percent='0',effective_from='2026-01-01')]
    p=module.business_import('preview','wb',kind='tax',rows=rows)
    assert p['change_counts']==dict(add=1,update=0,unchanged=0)
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    assert module.business_import('history','wb')['revisions'][0]['kind']=='tax'
    assert local.settings('wb','shop','2026-01-01')['tax']['rate_percent']=='15'
    assert module.business_import('history','ozon')['revisions']==[]


def test_review_pages_and_changes_are_explicit(local):
    rows=[dict(article='a',sku='123',amount='5',effective_from='2026-01-01'),dict(article='b',sku='456',amount='7',effective_from='2026-01-01')]
    p=module.business_import('preview','wb',kind='costs',rows=rows,limit=1)
    second=module.business_import('review','wb',preview_id=p['preview_id'],offset=1,limit=1)
    assert second['rows'][0]['sku']=='456'
    assert second['changes'][0]['before'] is None
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    rows[0]['amount']='6'
    p=module.business_import('preview','wb',kind='costs',rows=rows)
    assert p['change_counts']==dict(add=0,update=1,unchanged=1)
    assert p['changes'][0]['before']['amount']=='5'


def test_empty_cells_are_not_zero_or_empty_incoming(local):
    result=module.business_import('preview','wb',kind='costs',rows=[dict(article='a',sku='123',amount='',effective_from='2026-01-01')])
    assert result['status']=='invalid'
    result=module.business_import('preview','wb',kind='planning',rows=[dict(sku='123',incoming='',lead_days='0')])
    module.business_import('commit','wb',preview_id=result['preview_id'],confirmed=True)
    from readonly_mcp.inventory_settings import load_planning
    settings=load_planning(local,'wb','shop')['123']
    assert settings['lead_days']==0 and 'incoming' not in settings


def test_date_ranges_and_unknown_columns_block_preview(local):
    result=module.business_import('preview','wb',kind='expenses',date_from=date(2026,11,16),date_to=date(2026,11,22),
        rows=[dict(id='rent',date='2026-11-15',amount='10',description='Rent')])
    assert result['status']=='invalid'
    result=module.business_import('preview','wb',kind='costs',rows=[dict(article='a',sku='123',amount='5',effective_from='2026-01-01',unknown='x')])
    assert result['status']=='invalid'


def test_decimal_formatting_does_not_create_business_revision(local):
    row=dict(article='a',sku='123',amount='5.00',effective_from='2026-01-01')
    p=module.business_import('preview','wb',kind='costs',rows=[row])
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    row['amount']='5,0'
    p=module.business_import('preview','wb',kind='costs',rows=[row])
    assert p['change_counts']['unchanged']==1


def test_return_import_requires_exact_known_return_line(local):
    from readonly_mcp.profit_inputs import profit_context
    start=date(2026,11,16);end=date(2026,11,22)
    args=dict(kind='returns',date_from=start,date_to=end,rows=[dict(line_id='r1',amount='12')])
    assert module.business_import('preview','wb',**args)['status']=='invalid'
    ctx=profit_context('wb','shop',start,end,'business_profit_v1')
    local.save_snapshot(ctx,dict(trade_lines=[dict(line_id='r1',kind='return')]),complete=True)
    p=module.business_import('preview','wb',**args)
    assert p['status']=='ready_for_review'
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    inputs=local.latest_snapshot({**ctx,'dataset':'profit_inputs_v1'})['payload']
    assert inputs['returns']==[dict(line_id='r1',amount='12')]


def test_tax_amount_import_does_not_set_full_tax_confirmation(local):
    from readonly_mcp.profit_inputs import profit_context
    start=date(2026,11,16);end=date(2026,11,22)
    p=module.business_import('preview','ozon',kind='taxes',date_from=start,date_to=end,
        rows=[dict(id='tax',kind='income',amount='15,50',date='2026-11-17')])
    module.business_import('commit','ozon',preview_id=p['preview_id'],confirmed=True)
    value=local.latest_snapshot(profit_context('ozon','shop',start,end,'profit_inputs_v1'))['payload']
    assert value['taxes'][0]['amount']=='15.50' and value['taxes_complete'] is False


def test_parallel_commit_of_same_preview_is_applied_once(local):
    from concurrent.futures import ThreadPoolExecutor
    p=module.business_import('preview','wb',kind='costs',rows=[dict(article='a',sku='123',amount='5',effective_from='2026-01-01')])
    def commit(_):return module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(commit,range(2)))
    assert results[0]==results[1]
    assert local.settings_history('wb','shop')['revision_count']==1


def test_balance_import_checks_economic_duplicates_and_resets_completeness(local):
    from readonly_mcp.valuation_inputs import book_context
    start=date(2026,11,22)
    row=dict(id='bank',date=str(start),category='cash',amount='100',evidence_id='bank-document',description='Bank',allocation_note='Only this cabinet')
    p=module.business_import('preview','wb',kind='balance',date_from=start,date_to=start,rows=[row])
    assert p['status']=='ready_for_review'
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    book=local.latest_snapshot(book_context('wb','shop',start))['payload']['book']
    assert book['entries'][0]['amount']=='100'
    assert book['complete_categories']==[] and book['no_overlap_confirmed'] is False
    second={**row,'id':'other','category':'receivables'}
    result=module.business_import('preview','wb',kind='balance',date_from=start,date_to=start,rows=[second])
    assert result['status']=='invalid'


def test_identical_balance_import_preserves_confirmed_completeness(local):
    from readonly_mcp.valuation_inputs import book_context,ValuationBook,BalanceEntry
    start=date(2026,11,22)
    row=dict(id='bank',date=str(start),category='cash',amount='100',evidence_id='bank',description='Bank',allocation_note='Only this cabinet')
    book=ValuationBook(entries=[BalanceEntry(**row)],complete_categories=['cash'],no_overlap_confirmed=True)
    local.save_snapshot(book_context('wb','shop',start),dict(book=book.model_dump(mode='json')),complete=True)
    p=module.business_import('preview','wb',kind='balance',date_from=start,date_to=start,rows=[row])
    assert p['change_counts']['unchanged']==1
    module.business_import('commit','wb',preview_id=p['preview_id'],confirmed=True)
    current=local.latest_snapshot(book_context('wb','shop',start))['payload']['book']
    assert current['complete_categories']==['cash'] and current['no_overlap_confirmed'] is True
