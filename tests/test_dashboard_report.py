import asyncio
from datetime import date
import pytest
from readonly_mcp.business_store import BusinessStore

START=date(2026,11,16);END=date(2026,11,22)


def setup(monkeypatch,tmp_path):
 from readonly_mcp import dashboard_report as module
 monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path))
 monkeypatch.setattr(module,'active_cabinet',lambda market:market+'-shop')
 calls=[]
 async def component(kind,action,market,start,end,**kwargs):
  calls.append((kind,action,market,start))
  return {'status':'saved_partial','snapshot_id':11 if kind=='rnp' else 12}
 async def rnp(action,market,start,end,**kw):return await component('rnp',action,market,start,end,**kw)
 async def inventory(action,market,start,end,**kw):return await component('inventory',action,market,start,end,**kw)
 monkeypatch.setattr(module,'business_rnp',rnp);monkeypatch.setattr(module,'business_inventory',inventory)
 def assemble(store,cabinets,start,end,components,filters,compare_previous):
  return dict(status='saved_partial',data={'contract_version':'dashboard_contract_v1','cabinets':cabinets,'date_from':str(start),'date_to':str(end),'metrics':[]},view={'markets':{},'period':{'date_from':str(start),'date_to':str(end)}},components=components)
 monkeypatch.setattr(module,'assemble_dashboard',assemble)
 return module,calls


def test_one_request_orchestrates_both_markets_and_previous_period(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path)
 result=asyncio.run(module.business_dashboard(START,END,action='refresh'))
 assert result['status']=='saved_partial'
 assert len(calls)==6
 assert {c[2] for c in calls}=={'wb','ozon'}
 assert sum(c[0]=='inventory' for c in calls)==2
 assert sum(c[3]==date(2026,11,9) for c in calls)==2
 assert result['dashboard_path'].endswith('.html')
 assert result['source_policy']=='native_mcp_and_confirmed_local_only'


def test_pause_does_not_repeat_finished_components_and_saved_never_calls_apis(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path);original=module.business_inventory;count=[0]
 async def pending(*a,**kw):
  count[0]+=1
  if count[0]==1:return {'status':'in_progress','retry_after':1}
  return await original(*a,**kw)
 monkeypatch.setattr(module,'business_inventory',pending)
 first=asyncio.run(module.business_dashboard(START,END,action='refresh'))
 assert first['status']=='in_progress'
 second=asyncio.run(module.business_dashboard(START,END,action='refresh'))
 assert second['status']=='saved_partial';assert first['run_id']==second['run_id']
 assert calls.count(('rnp','refresh','wb',START))==1
 async def denied(*args,**kwargs):raise AssertionError('API forbidden')
 monkeypatch.setattr(module,'business_rnp',denied);monkeypatch.setattr(module,'business_inventory',denied)
 saved=asyncio.run(module.business_dashboard(START,END,action='saved'))
 assert saved['snapshot_id']==second['snapshot_id']
 assert asyncio.run(module.business_dashboard(START,END,action='export',export_format='json'))['path'].endswith('.json')


def test_one_failed_market_does_not_erase_the_other(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path);original=module.business_rnp
 async def fail(action,market,*args,**kw):
  if market=='ozon':return {'status':'source_unavailable'}
  return await original(action,market,*args,**kw)
 monkeypatch.setattr(module,'business_rnp',fail)
 result=asyncio.run(module.business_dashboard(START,END,action='refresh'))
 assert result['components']['ozon:current:rnp']['status']=='source_unavailable'
 assert result['components']['wb:current:rnp']['status']=='saved_partial'


def test_assemble_uses_only_local_actions_and_rejects_oversized_period(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path)
 asyncio.run(module.business_dashboard(START,END,action='assemble'))
 assert all(c[1]=='assemble' for c in calls)
 with pytest.raises(ValueError):asyncio.run(module.business_dashboard(date(2026,10,1),END,action='refresh'))


def test_dashboard_threshold_settings_are_explicit_and_saved_does_not_mutate(monkeypatch,tmp_path):
 from readonly_mcp.dashboard_alerts import AlertThresholds
 from readonly_mcp.dashboard_alert_settings import load_thresholds
 module,_=setup(monkeypatch,tmp_path)
 asyncio.run(module.business_dashboard(START,END,action='assemble',markets=['wb'],alert_thresholds=AlertThresholds(max_drr_percent='30')))
 assert load_thresholds(BusinessStore(),'wb','wb-shop')[0].max_drr_percent==30
 assert load_thresholds(BusinessStore(),'ozon','ozon-shop')[1] is None
 with pytest.raises(ValueError):asyncio.run(module.business_dashboard(START,END,action='saved',alert_thresholds=AlertThresholds()))


def test_public_tool_accepts_validated_partial_thresholds(monkeypatch,tmp_path):
 from readonly_mcp.server import build
 from readonly_mcp.dashboard_alert_settings import load_thresholds
 setup(monkeypatch,tmp_path)
 gateway=build()
 asyncio.run(gateway.call_tool('business_dashboard',dict(date_from=str(START),date_to=str(END),action='assemble',markets=['wb'],alert_thresholds={'stock_cover_days':'9'})))
 assert load_thresholds(BusinessStore(),'wb','wb-shop')[0].stock_cover_days==9


def test_progress_keeps_previous_dashboard_and_overrides_status_safely(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path)
 first=asyncio.run(module.business_dashboard(START,END))
 async def pending(*a,**kw):return {'status':'in_progress','retry_after':1}
 monkeypatch.setattr(module,'business_rnp',pending)
 progress=asyncio.run(module.business_dashboard(START,END))
 assert progress['status']=='in_progress';assert progress['snapshot_id']==first['snapshot_id']
 assert progress['dashboard_path']==first['dashboard_path']


def test_deadline_cancels_inflight_component_and_keeps_finished_work(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path);original=module.business_inventory;cancelled=[]
 monkeypatch.setattr(module.collection,'CALL_BUDGET',0.03)
 async def slow(*a,**kw):
  try:await asyncio.sleep(10)
  finally:cancelled.append(True)
 monkeypatch.setattr(module,'business_inventory',slow)
 assert asyncio.run(module.business_dashboard(START,END))['status']=='in_progress'
 assert cancelled==[True]
 monkeypatch.setattr(module,'business_inventory',original)
 result=asyncio.run(module.business_dashboard(START,END))
 assert result['status']=='saved_partial'
 assert calls.count(('rnp','refresh','wb',START))==1


def test_failed_market_retry_reuses_successful_components(monkeypatch,tmp_path):
 module,calls=setup(monkeypatch,tmp_path);original=module.business_rnp
 async def fail(action,market,*a,**kw):
  if market=='ozon':return {'status':'source_unavailable'}
  return await original(action,market,*a,**kw)
 monkeypatch.setattr(module,'business_rnp',fail)
 assert asyncio.run(module.business_dashboard(START,END))['status']=='saved_partial'
 monkeypatch.setattr(module,'business_rnp',original)
 asyncio.run(module.business_dashboard(START,END))
 assert calls.count(('rnp','refresh','wb',START))==1


def test_finished_native_component_is_recovered_after_lost_parent_result(monkeypatch,tmp_path):
 from readonly_mcp.dashboard_state import component_context
 module,calls=setup(monkeypatch,tmp_path);original=module.business_rnp;count=[0]
 async def finish_then_yield(action,market,start,end,**kwargs):
  if market!='wb' or start!=START:return await original(action,market,start,end,**kwargs)
  count[0]+=1
  ctx=component_context(market,market+'-shop',start,end,'rnp');store=BusinessStore()
  async def work():
   identifier=store.save_snapshot(ctx,{'status':'saved_partial','context':ctx},complete=True)
   return {'status':'saved_partial','snapshot_id':identifier}
  result=await module.collection.run_collection(ctx,{'history_periods':4,'maturity_days':28,'refresh_components':True},work,lambda:None,store=store)
  if count[0]==1:raise module.collection.CollectionPaused(1)
  return result
 monkeypatch.setattr(module,'business_rnp',finish_then_yield)
 assert asyncio.run(module.business_dashboard(START,END))['status']=='in_progress'
 assert asyncio.run(module.business_dashboard(START,END))['status']=='saved_partial'
 assert count==[1]
