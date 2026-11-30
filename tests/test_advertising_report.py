import asyncio
from datetime import date
from pathlib import Path
from readonly_mcp import advertising_report as module


def setup(monkeypatch,tmp_path):
 monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
 monkeypatch.setattr(module,'active_cabinet',lambda m:'shop')
 monkeypatch.setattr(module,'performance_cabinet',lambda:'shop')
 async def start(a,b):return dict(controls={'1':'10'},inventory=[{'id':'1','advObjectType':'SKU','PaymentType':'CPC'}],jobs=[{'kind':'cpc','campaign_id':'1'}],complete=False,performance_cabinet='shop',control_complete=True)
 async def advance(plan,a,b,save):
  plan[0]['result']={'products':[{'sku':'10','expense_rub':'10'}],'expense_rub':'10'};save();return True
 async def bases(*args):return {'10':{'ordered_rub':'100','sales_rub':'90','realized_rub':'80'}},True,'shop'
 monkeypatch.setattr(module,'start_ozon',start);monkeypatch.setattr(module,'advance_jobs',advance);monkeypatch.setattr(module,'seller_bases',bases)


def call(action='refresh',**kwargs):return asyncio.run(module.business_advertising(action,'ozon',date(2026,11,22),date(2026,11,22),**kwargs))


def test_report_saves_and_exports_without_network(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path);r=call()
 assert r['summary']['drr_in_orders']==10
 assert 'fragments' not in r
 async def fail(*args):raise AssertionError('Unexpected network')
 monkeypatch.setattr(module,'start_ozon',fail);monkeypatch.setattr(module,'seller_bases',fail)
 assert call('saved')['summary']['expense_rub']=='10'
 e=call('export');assert Path(e['path']).is_file()
 assert Path(e['path']).stat().st_mode&0o777==0o600


def test_pending_jobs_resume_from_checkpoint_and_do_not_replace_saved_report(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path);call()
 async def pending(plan,*args):plan[0]['report_id']='11111111-1111-4111-8111-111111111111';args[-1]();return False
 monkeypatch.setattr(module,'advance_jobs',pending)
 assert call()['status']=='in_progress'
 async def no_new(*args):raise AssertionError('Unexpected regeneration')
 monkeypatch.setattr(module,'start_ozon',no_new)
 assert call()['status']=='in_progress'
 assert call('saved')['summary']['expense_rub']=='10'


def test_failed_bases_do_not_become_zero_revenue(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path)
 async def failed(*args):raise ValueError('Missing seller data')
 monkeypatch.setattr(module,'seller_bases',failed)
 r=call()
 assert r['bases_status']=='unavailable'
 assert r['summary']['drr_in_orders'] is None
 assert r['summary']['expense_rub']=='10'


def test_performance_cabinet_mismatch_prevents_join(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path);monkeypatch.setattr(module,'performance_cabinet',lambda:'other')
 import pytest
 with pytest.raises(ValueError):call()


def test_explicit_resume_uuid_recovers_checkpoint_without_creating_new_job(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path)
 async def pending(plan,a,b,save):save();return False
 monkeypatch.setattr(module,'advance_jobs',pending)
 assert call()['status']=='in_progress'
 captured=[]
 async def check(plan,a,b,save):captured.append(plan[0]['report_id']);return False
 monkeypatch.setattr(module,'advance_jobs',check)
 result=call(resume_report_ids={'1':'11111111-1111-4111-8111-111111111111'})
 assert result['status']=='in_progress'
 assert captured==['11111111-1111-4111-8111-111111111111']


def test_repeating_same_resume_uuid_is_idempotent_after_ads_finish(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path)
 async def bases_failed(*args):raise ValueError('temporary sales failure')
 monkeypatch.setattr(module,'seller_bases',bases_failed)
 ids={'1':'11111111-1111-4111-8111-111111111111'}
 assert call(resume_report_ids=ids)['status']=='saved_partial'
 assert call(resume_report_ids=ids)['status']=='saved_partial'


def test_confirmed_media_is_accounted_and_clusters_are_detail_not_extra_cost(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path)
 async def collect(*args):return dict(controls={'1':'20','media:1':'100'},control_complete=True,source={},raw={},
  fragments=[{'campaign_id':'1','scope':'wb_fullstats','expense_rub':'20','products':[{'sku':'10','expense_rub':'20'}]},
   {'campaign_id':'media:1','scope':'wb_media','expense_rub':'100','products':[],'shared_scope':True}],
  clusters={'status':'ok','rows':[{'expense_rub':'10','cluster':'x'}],'summary':{'expense_rub':'10'},'raw':[]})
 monkeypatch.setattr(module,'collect_wb',collect)
 r=asyncio.run(module.business_advertising('refresh','wb',date(2026,11,22),date(2026,11,22)))
 assert r['status']=='saved_with_shared_costs'
 assert r['summary']['expense_rub']=='120'
 assert r['summary']['confirmed_shared_expense_rub']=='100'
 assert 'rows' not in r['cluster_analysis']
 assert r['cluster_analysis']['summary']['expense_rub']=='10'
 full=asyncio.run(module.business_advertising('saved','wb',date(2026,11,22),date(2026,11,22),include_details=True))
 assert len(full['cluster_analysis']['rows'])==1


def test_pending_report_preserves_known_account_control_without_claiming_sku_completeness(monkeypatch,tmp_path):
 setup(monkeypatch,tmp_path)
 async def pending(*args):return False
 monkeypatch.setattr(module,'advance_jobs',pending)
 result=call()
 assert result['status']=='in_progress'
 assert result['summary']['expense_rub']=='10'
 assert not result['summary']['allocation_complete']
 assert not result['summary']['control_reconciliation_complete']
 saved=call('saved')
 assert saved['status']=='saved_partial'
 assert saved['summary']['expense_rub']=='10'
