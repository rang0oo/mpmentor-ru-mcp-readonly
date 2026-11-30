import asyncio
from datetime import date
from readonly_mcp import advertising_jobs as jobs


def test_plan_selects_historical_spend_not_current_active_status_and_types():
 inventory=[{'id':'1','advObjectType':'SKU','PaymentType':'CPC','state':'INACTIVE'},
            {'id':'2','advObjectType':'SEARCH_PROMO','PaymentType':'CPO'},
            {'id':'3','advObjectType':'ALL_SKU_PROMO','PaymentType':'CPO'},
            {'id':'4','advObjectType':'REF_VK','PaymentType':'INVALID'}]
 plan=jobs.make_plan({'1':'10','2':'20','3':'30','4':'5'},inventory)
 assert [j['kind'] for j in plan]==['cpc','cpo_selected','cpo_all_orders']
 assert plan[0]['campaign_id']=='1'


def test_pending_uuid_is_saved_and_reused_without_new_generation(monkeypatch):
 plan=[{'kind':'cpc','campaign_id':'1'}];saved=[];calls=[]
 async def report(kind,start,end,**kwargs):
  calls.append(kwargs)
  return {'status':'in_progress','report_id':'11111111-1111-4111-8111-111111111111'}
 monkeypatch.setattr(jobs,'get_ozon_advertising_details',report)
 async def submit(*args):return '11111111-1111-4111-8111-111111111111'
 monkeypatch.setattr(jobs,'submit_report',submit)
 asyncio.run(jobs.advance_jobs(plan,date(2026,11,22),date(2026,11,22),lambda:saved.append(plan[0].copy())))
 asyncio.run(jobs.advance_jobs(plan,date(2026,11,22),date(2026,11,22),lambda:saved.append(plan[0].copy())))
 assert str(calls[0]['report_id'])=='11111111-1111-4111-8111-111111111111'
 assert str(calls[1]['report_id'])=='11111111-1111-4111-8111-111111111111'
 assert any(item.get('report_id') for item in saved)


def test_selected_combo_and_cpo_form_one_controlled_fragment():
 fragment=jobs.to_fragment({'kind':'cpo_selected','campaign_id':'2','result':{'products':[
  {'sku':'10','combo_expense_rub':'7','cpo_expense_rub':'3'}]}})
 assert fragment['expense_rub']=='10'
 assert fragment['products'][0]['expense_rub']=='10'
 assert fragment['products'][0]['combo_expense_rub']=='7'


def test_uuid_checkpoint_survives_poll_failure(monkeypatch):
 plan=[{'kind':'cpc','campaign_id':'1'}];saved=[]
 async def submit(*args):return '11111111-1111-4111-8111-111111111111'
 async def fail(*args,**kwargs):raise ValueError('poll failed')
 monkeypatch.setattr(jobs,'submit_report',submit)
 monkeypatch.setattr(jobs,'get_ozon_advertising_details',fail)
 import pytest
 with pytest.raises(ValueError):asyncio.run(jobs.advance_jobs(plan,date(2026,11,22),date(2026,11,22),lambda:saved.append(plan[0].copy())))
 assert saved[-1]['report_id']=='11111111-1111-4111-8111-111111111111'


def test_old_zero_spend_instrument_does_not_hide_current_controlled_instrument():
 inventory=[{'id':'1','advObjectType':'SEARCH_PROMO','PaymentType':'CPO'},
            {'id':'2','advObjectType':'SEARCH_PROMO','PaymentType':'CPO'}]
 assert len(jobs.make_plan({'1':'10'},inventory))==1
 assert jobs.make_plan({'1':'10','2':'5'},inventory)==[]


def test_known_non_sku_campaigns_are_shared_unknown_formats_are_not_silently_confirmed():
 task={'controls':{'1':'10','2':'7'},'inventory':[{'id':'1','advObjectType':'REF_VK'},{'id':'2','advObjectType':'FUTURE'}]}
 r=jobs.shared_fragments(task)
 assert len(r)==1
 assert r[0]['campaign_id']=='1'
 assert r[0]['shared_scope']
 assert r[0]['products']==[]


def test_explicit_429_rejection_is_retryable_without_marking_submission_uncertain(monkeypatch):
 from readonly_mcp.ozon_advertising import ReportRateLimited
 import pytest
 plan=[{'kind':'cpc','campaign_id':'1'}];saved=[]
 async def limited(*args):raise ReportRateLimited(60)
 monkeypatch.setattr(jobs,'submit_report',limited)
 with pytest.raises(ReportRateLimited):asyncio.run(jobs.advance_jobs(plan,date(2026,11,22),date(2026,11,22),lambda:saved.append(plan[0].copy())))
 assert plan[0]['submission_state']=='not_submitted'
 assert 'report_id' not in plan[0]


def test_transport_uncertainty_is_never_converted_to_retryable_rejection(monkeypatch):
 import pytest
 plan=[{'kind':'cpc','campaign_id':'1'}]
 async def uncertain(*args):raise TimeoutError('Uncertain delivery')
 monkeypatch.setattr(jobs,'submit_report',uncertain)
 with pytest.raises(TimeoutError):asyncio.run(jobs.advance_jobs(plan,date(2026,11,22),date(2026,11,22),lambda:None))
 assert plan[0]['submission_state']=='uncertain'


def test_pending_report_does_not_trigger_parallel_report_submission(monkeypatch):
 plan=[{'kind':'cpc','campaign_id':'1'},{'kind':'cpc','campaign_id':'2'}];submitted=[]
 async def submit(kind,start,end,campaign):
  submitted.append(campaign);return '11111111-1111-4111-8111-111111111111'
 async def pending(*args,**kwargs):return dict(status='in_progress')
 monkeypatch.setattr(jobs,'submit_report',submit);monkeypatch.setattr(jobs,'get_ozon_advertising_details',pending)
 assert asyncio.run(jobs.advance_jobs(plan,date(2026,11,22),date(2026,11,22),lambda:None)) is False
 assert submitted==['1']
