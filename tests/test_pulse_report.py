import asyncio,json
from datetime import date
from pathlib import Path
from readonly_mcp import pulse_report as module
from test_pulse_analysis import history

START=date(2026,11,16);END=date(2026,11,22)


def setup(monkeypatch,tmp_path,market="wb"):
    monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path));monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
    context=dict(market=market,cabinet='shop',date_from=str(START),date_to=str(END),currency='RUB')
    async def source(*args,**kwargs):return dict(periods=history([100]*11),funnel_status='available',cohort_status='native_order_cohort',history_complete=True,raw=[])
    async def ads(*args,**kwargs):return dict(context=context,status='saved',summary=dict(expense_rub='20',control_reconciliation_complete=True,allocation_complete=True),products=[])
    async def profit(*args,**kwargs):return dict(context=context,status='needs_inputs',summary=dict(profit=None),by_sku={},questions=[dict(kind='cost')])
    monkeypatch.setattr(module,'collect_pulse',source);monkeypatch.setattr(module,'business_advertising',ads);monkeypatch.setattr(module,'business_profit',profit)


def call(action='refresh',**kwargs):return asyncio.run(module.business_rnp(action,'wb',START,END,**kwargs))


def test_saved_export_do_not_fetch_and_display_limit_does_not_change_totals(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    result=call(limit=1)
    assert result['summary']['ordered_units']=='100'
    assert result['context']['date_basis']=='see_components'
    assert result['profit_questions']==[dict(kind='cost')]
    async def forbidden(*args,**kwargs):raise AssertionError('Network forbidden')
    monkeypatch.setattr(module,'collect_pulse',forbidden);monkeypatch.setattr(module,'business_profit',forbidden);monkeypatch.setattr(module,'business_advertising',forbidden)
    assert call('saved')['summary']==result['summary']
    exported=call('export');assert Path(exported['path']).stat().st_mode&0o777==0o600
    assert json.loads(Path(exported['path']).read_text())['summary']==result['summary']


def test_pending_ad_job_resumes_without_recollecting_funnel_or_finance(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    original=module.business_advertising;count=0
    async def pending(*args,**kwargs):
        nonlocal count;count+=1
        return dict(status='in_progress',retry_after=10) if count==1 else await original(*args,**kwargs)
    monkeypatch.setattr(module,'business_advertising',pending)
    assert call()['status']=='in_progress'
    async def forbidden(*args,**kwargs):raise AssertionError('Repeated completed source')
    monkeypatch.setattr(module,'collect_pulse',forbidden);monkeypatch.setattr(module,'business_profit',forbidden)
    assert call()['status']=='saved_partial'


def test_failed_refresh_preserves_existing_copy(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);saved=call()
    async def failed(*args,**kwargs):raise ValueError('source unavailable')
    monkeypatch.setattr(module,'collect_pulse',failed)
    assert call()['status']=='unavailable'
    assert call('saved')['summary']==saved['summary']


def test_interrupted_wb_history_resumes_checked_reads(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);original=module.collect_pulse;count=0
    async def interrupted(*args,**kwargs):
        nonlocal count;count+=1
        if count==1:
            kwargs['checkpoint']([dict(operation_id='wb_analytics_funnel',body={'offset':0},data={'checked':True})])
            raise ValueError('Temporary source failure')
        assert kwargs['cached_reads'][0]['data']['checked'] is True
        return await original(*args,**kwargs)
    monkeypatch.setattr(module,'collect_pulse',interrupted)
    assert call()['status']=='unavailable'
    assert call()['status']=='saved_partial'


def test_assemble_uses_saved_history_without_source_calls(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);first=call()
    async def forbidden(*args,**kwargs):raise AssertionError('Network forbidden')
    monkeypatch.setattr(module,'collect_pulse',forbidden)
    original_profit=module.business_profit;original_ads=module.business_advertising
    async def profit(action,*args,**kwargs):
        assert action=='calculate'
        return await original_profit(action,*args,**kwargs)
    async def ads(action,*args,**kwargs):
        assert action=='saved'
        return await original_ads(action,*args,**kwargs)
    monkeypatch.setattr(module,'business_profit',profit);monkeypatch.setattr(module,'business_advertising',ads)
    assert call('assemble')['summary']==first['summary']


def test_pending_ads_return_exportable_preview_with_known_account_drr(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path)
    async def pending(*args,**kwargs):return dict(status='in_progress',retry_after=10,summary=dict(expense_rub='20',control_reconciliation_complete=False,allocation_complete=False),products=[])
    monkeypatch.setattr(module,'business_advertising',pending)
    result=call()
    assert result['status']=='in_progress'
    assert result['preview']['summary']['drr_in_orders_percent']==2.0
    assert call('saved')['status']=='in_progress'
    assert Path(call('export')['path']).exists()


def test_preview_respects_display_limit_and_hides_history_but_export_keeps_it(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);original=module.collect_pulse
    async def source(*args,**kwargs):
        data=await original(*args,**kwargs)
        for period in data['periods']:period['rows']['20']={**period['rows']['10'],'ordered_units':'1','ordered_rub':'10'}
        return data
    async def pending(*args,**kwargs):return dict(status='in_progress',summary=dict(expense_rub='20'),products=[])
    monkeypatch.setattr(module,'collect_pulse',source);monkeypatch.setattr(module,'business_advertising',pending)
    result=call(limit=1)['preview']
    assert len(result['products'])==1
    assert 'history' not in result
    raw=json.loads(Path(call('export')['path']).read_text())
    assert len(raw['products'])==2
    assert 'history' in raw


def test_call_budget_returns_progress_and_resumes_inside_source(monkeypatch,tmp_path):
    from readonly_mcp import collection
    setup(monkeypatch,tmp_path);original=module.collect_pulse;clock=[0.0];fetched=[]
    monkeypatch.setattr(collection,'monotonic',lambda:clock[0])
    async def source(*args,**kwargs):
        async def page(i):fetched.append(i);clock[0]+=80;return {'page':i}
        await collection.read('first-page',lambda:page(1))
        await collection.read('second-page',lambda:page(2))
        return await original(*args,**kwargs)
    monkeypatch.setattr(module,'collect_pulse',source)
    first=call();assert first['status']=='in_progress';assert fetched==[1]
    second=call();assert second['status']=='saved_partial';assert fetched==[1,2]
    assert second['collection']['run_id']==first['run_id']


def test_financial_progress_is_not_frozen_as_finished_profit(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);original=module.business_profit;calls=[]
    async def profit(*args,**kwargs):
        calls.append(1)
        if len(calls)==1:return {'status':'in_progress','retry_after':10}
        return await original(*args,**kwargs)
    monkeypatch.setattr(module,'business_profit',profit)
    assert call()['status']=='in_progress'
    assert call()['status']=='saved_partial';assert calls==[1,1]


def test_budget_pause_preserves_last_report(monkeypatch,tmp_path):
    from readonly_mcp import collection
    setup(monkeypatch,tmp_path);first=call();clock=[0.0]
    monkeypatch.setattr(collection,'monotonic',lambda:clock[0])
    async def source(*args,**kwargs):
        async def page():clock[0]+=80;return 1
        await collection.read('a',page);await collection.read('b',page)
    monkeypatch.setattr(module,'collect_pulse',source)
    assert call()['status']=='in_progress'
    assert call('saved')['snapshot_id']==first['snapshot_id']


def test_temporary_finance_failure_is_retried_without_recollecting_funnel(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);original=module.business_profit;calls=[]
    async def profit(*args,**kwargs):
        calls.append(1)
        return {'status':'source_unavailable'} if len(calls)==1 else await original(*args,**kwargs)
    monkeypatch.setattr(module,'business_profit',profit)
    assert call()['status']=='unavailable'
    async def forbidden(*args,**kwargs):raise AssertionError('Repeated completed funnel')
    monkeypatch.setattr(module,'collect_pulse',forbidden)
    assert call()['status']=='saved_partial'


def test_advertising_progress_keeps_last_finished_partial_report(monkeypatch,tmp_path):
    setup(monkeypatch,tmp_path);first=call()
    async def pending(*args,**kwargs):return {'status':'in_progress','summary':{'expense_rub':'20'},'products':[]}
    monkeypatch.setattr(module,'business_advertising',pending)
    assert call()['status']=='in_progress'
    assert call('saved')['snapshot_id']==first['snapshot_id']


def test_ozon_identity_pause_resumes_without_restarting_completed_ads(monkeypatch,tmp_path):
    from readonly_mcp import ozon_identity_report as identity
    from readonly_mcp.ozon_identity import IdentityRegistry,resolve_identities
    from readonly_mcp.business_store import BusinessStore
    from readonly_mcp import collection
    setup(monkeypatch,tmp_path,market="ozon")
    monkeypatch.setattr(identity,'active_cabinet',lambda market:'shop')
    calls=[]
    async def lookup(action,skus):
        calls.append(skus)
        if len(calls)==1:raise collection.CollectionPaused(1)
        records=resolve_identities(skus,[dict(id=100,sku=10,offer_id='a',currency_code='RUB',is_discounted=False)],[], '2026-11-25T10:00:00Z')
        IdentityRegistry(BusinessStore(),'shop').save(records)
        return {'status':'saved','records':records}
    monkeypatch.setattr(identity,'ozon_product_identity',lookup)
    def ozon(action):return asyncio.run(module.business_rnp(action,'ozon',START,END))
    assert ozon('refresh')['status']=='in_progress'
    async def forbidden(*args,**kwargs):raise AssertionError('Repeated completed source')
    monkeypatch.setattr(module,'collect_pulse',forbidden);monkeypatch.setattr(module,'business_profit',forbidden);monkeypatch.setattr(module,'business_advertising',forbidden)
    result=ozon('refresh')
    assert result['products'][0]['identity']['status']=='confirmed'
    assert result['quality']['product_identity']['unresolved_skus']==[]
    assert calls==[['10'],['10']]
    assert ozon('saved')['summary']==result['summary']


def test_ozon_assemble_never_refreshes_identity_and_reports_unchecked(monkeypatch,tmp_path):
    from readonly_mcp import ozon_identity_report as identity
    setup(monkeypatch,tmp_path,market="ozon")
    async def unavailable(*args,**kwargs):return {'status':'source_unavailable'}
    monkeypatch.setattr(identity,'ozon_product_identity',unavailable)
    result=asyncio.run(module.business_rnp('refresh','ozon',START,END))
    assert result['summary']['ordered_units']=='100'
    assert result['quality']['product_identity']['status']=='source_unavailable'
    async def forbidden(*args,**kwargs):raise AssertionError('Network forbidden')
    monkeypatch.setattr(identity,'ozon_product_identity',forbidden)
    result=asyncio.run(module.business_rnp('assemble','ozon',START,END))
    assert result['products'][0]['identity']['status']=='not_checked'
    assert result['quality']['product_identity']['unresolved_skus']==['10']


def test_new_discount_recalculates_profit_even_after_pause(monkeypatch,tmp_path):
    from readonly_mcp import ozon_identity_report as identity,collection
    from readonly_mcp.ozon_identity import IdentityRegistry,resolve_identities
    from readonly_mcp.business_store import BusinessStore
    setup(monkeypatch,tmp_path,market='ozon');original_profit=module.business_profit
    async def lookup(action,skus):
        records=resolve_identities(skus,[dict(id=100,sku=20,offer_id='a',currency_code='RUB',is_discounted=False)],
            [dict(discounted_sku=10,sku=20)],'2026-11-25T10:00:00Z')
        IdentityRegistry(BusinessStore(),'shop').save(records)
        raise collection.CollectionPaused(1)
    monkeypatch.setattr(identity,'ozon_product_identity',lookup)
    calls=[]
    async def profit(action,*args,**kwargs):
        calls.append(action)
        if calls==['refresh','calculate']:raise collection.CollectionPaused(1)
        return await original_profit(action,*args,**kwargs)
    monkeypatch.setattr(module,'business_profit',profit)
    assert asyncio.run(module.business_rnp('refresh','ozon',START,END))['status']=='in_progress'
    async def forbidden(*args,**kwargs):raise AssertionError('Repeated completed source')
    monkeypatch.setattr(module,'collect_pulse',forbidden);monkeypatch.setattr(module,'business_advertising',forbidden)
    monkeypatch.setattr(identity,'ozon_product_identity',forbidden)
    assert asyncio.run(module.business_rnp('refresh','ozon',START,END))['status']=='in_progress'
    report=asyncio.run(module.business_rnp('refresh','ozon',START,END))
    assert report['status']=='saved_partial';assert calls==['refresh','calculate','calculate']
    assert any(q['kind']=='discounted_cost' and q['sku']=='10' for q in report['profit_questions'])
