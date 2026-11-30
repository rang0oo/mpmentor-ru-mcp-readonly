import asyncio
from datetime import date
import pytest
from readonly_mcp import collection as module
from readonly_mcp.business_store import BusinessStore

CONTEXT=dict(market='wb',cabinet='shop',dataset='full_rnp_v1',date_from='2026-11-09',date_to='2026-11-15',date_basis='see_components',currency='RUB')

def run(work,store,options=None):return asyncio.run(module.run_collection(CONTEXT,options or {},work,lambda:None,store=store))

def test_yield_and_new_invocation_reuse_completed_pages_without_background_work(monkeypatch,tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3');clock=[0.0];fetched=[]
 monkeypatch.setattr(module,'monotonic',lambda:clock[0])
 async def work():
  module.set_phase('finance')
  async def fetch(page):fetched.append(page);clock[0]+=80;return dict(page=page)
  a=await module.read('page-1',lambda:fetch(1));b=await module.read('page-2',lambda:fetch(2))
  return dict(status='saved',pages=[a,b])
 first=run(work,store)
 assert first['status']=='in_progress'
 assert fetched==[1]
 assert first['progress']['phase']=='finance'
 second=run(work,store)
 assert second['status']=='saved'
 assert fetched==[1,2]
 assert second['collection']['run_id']==first['run_id']
 assert second['pages']==[{'page':1},{'page':2}]


def test_cancellation_keeps_only_finished_reads(monkeypatch,tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3');cancel=[True];fetched=[]
 async def work():
  async def fetch(page):
   fetched.append(page)
   if page==2 and cancel[0]:raise asyncio.CancelledError()
   return page
  return dict(status='saved',rows=[await module.read(str(i),lambda i=i:fetch(i)) for i in (1,2)])
 with pytest.raises(asyncio.CancelledError):run(work,store)
 cancel[0]=False
 assert run(work,store)['rows']==[1,2]
 assert fetched==[1,2,2]


def test_changed_options_start_new_collection_and_success_does_not_cache_forever(tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3');calls=[]
 async def work():
  async def fetch():calls.append(1);return len(calls)
  return dict(status='saved',value=await module.read('page',fetch))
 assert run(work,store,{'history':4})['value']==1
 assert run(work,store,{'history':5})['value']==2
 assert run(work,store,{'history':5})['value']==3


def test_long_delay_is_saved_without_sleeping_or_detached_tasks(monkeypatch,tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3');now=[1000.0];sleeps=[]
 monkeypatch.setattr(module,'time',lambda:now[0]);monkeypatch.setattr(module,'CALL_BUDGET',1)
 async def sleep(seconds):sleeps.append(seconds)
 monkeypatch.setattr(module.asyncio,'sleep',sleep)
 async def work():
  await module.sleep(60)
  return {'status':'saved'}
 first=run(work,store);assert first['status']=='in_progress';assert first['retry_after']==60;assert sleeps==[]
 now[0]+=60
 assert run(work,store)['status']=='saved';assert sleeps==[]


def test_guard_blocks_replay_after_cabinet_change(tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3')
 async def work():return {'status':'saved','value':await module.read('page',lambda:asyncio.sleep(0,result=1))}
 def reject():raise ValueError('Cabinet changed')
 with pytest.raises(ValueError):asyncio.run(module.run_collection(CONTEXT,{},work,reject,store=store))


def test_cache_returns_independent_values_and_no_failed_reads(tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3');calls=[]
 async def work():
  async def fetch():calls.append(1);return {'values':[1]}
  a=await module.read('page',fetch);a['values'].append(2)
  b=await module.read('page',fetch)
  return {'status':'saved','value':b}
 assert run(work,store)['value']=={'values':[1]};assert calls==[1]


def test_concurrent_periods_in_one_cabinet_do_not_duplicate_source_reads(tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3')
 async def scenario():
  entered=asyncio.Event();release=asyncio.Event()
  async def first():entered.set();await release.wait();return {'status':'saved'}
  a=asyncio.create_task(module.run_collection(CONTEXT,{},first,lambda:None,store=store))
  await entered.wait()
  async def forbidden():raise AssertionError('Concurrent network request')
  b=await module.run_collection({**CONTEXT,'date_from':'2026-11-16','date_to':'2026-11-22'}, {},forbidden,lambda:None,store=store)
  release.set();await a
  return b
 assert asyncio.run(scenario())['reason']=='collection_already_running'


def test_actual_financial_cursor_and_rate_wait_continue_after_two_yields(monkeypatch,tmp_path):
 from readonly_mcp import expense_sources
 from wb_mcp import server
 store=BusinessStore(tmp_path/'business.sqlite3');clock=[1000.0];calls=[]
 monkeypatch.setattr(module,'time',lambda:clock[0]);monkeypatch.setattr(module,'monotonic',lambda:clock[0])
 async def sleep(seconds):clock[0]+=seconds
 monkeypatch.setattr(module.asyncio,'sleep',sleep)
 async def native(spec,*,json_body):
  calls.append((spec.operation_id,json_body.get('rrdId')));clock[0]+=30
  return {'ok':True,'data':[{'rrdId':1}] if json_body.get('rrdId')==0 else []}
 monkeypatch.setattr(server.client,'call_spec',native)
 async def work():
  rows,types,source=await expense_sources.collect_expenses('wb',date(2026,11,9),date(2026,11,15))
  return dict(status='saved',rows=rows,source=source)
 assert run(work,store)['status']=='in_progress'
 assert run(work,store)['status']=='in_progress'
 result=run(work,store);assert result['status']=='saved';assert result['rows']==[{'rrdId':1}]
 assert calls==[('wb_post_api_finance_sales_reports_detailed',0),('wb_post_api_finance_sales_reports_detailed',1),('wb_post_api_finance_sales_reports_list',None)]


def test_ozon_uuid_survives_yield_and_polling_is_fresh(monkeypatch,tmp_path):
 from readonly_mcp import advertising_jobs
 store=BusinessStore(tmp_path/'business.sqlite3');clock=[0.0];submits=[];polls=[]
 monkeypatch.setattr(module,'monotonic',lambda:clock[0])
 checkpoint={**CONTEXT,'dataset':'test_ad_jobs'}
 async def submit(*args):submits.append(1);clock[0]+=80;return '11111111-1111-4111-8111-111111111111'
 async def poll(*args,**kwargs):
  async def fetch():polls.append(str(kwargs['report_id']));return {'status':'in_progress' if len(polls)==1 else 'ok'}
  return await module.read('poll',fetch,cache=False)
 monkeypatch.setattr(advertising_jobs,'submit_report',submit);monkeypatch.setattr(advertising_jobs,'get_ozon_advertising_details',poll)
 async def work():
  prior=store.latest_snapshot(checkpoint);plan=prior['payload'] if prior else [{'kind':'cpc','campaign_id':'1'}]
  def save():store.save_snapshot(checkpoint,plan,complete=True)
  ready=await advertising_jobs.advance_jobs(plan,date(2026,11,9),date(2026,11,15),save)
  return {'status':'saved' if ready else 'in_progress'}
 assert run(work,store)['status']=='in_progress';assert polls==[]
 assert run(work,store)['status']=='in_progress'
 assert run(work,store)['status']=='saved'
 assert submits==[1];assert polls==['11111111-1111-4111-8111-111111111111']*2


def test_deadline_cancels_inflight_work_instead_of_leaving_background_task(monkeypatch,tmp_path):
 store=BusinessStore(tmp_path/'business.sqlite3');cancelled=[]
 monkeypatch.setattr(module,'CALL_BUDGET',0.01)
 async def work():
  try:await asyncio.Event().wait()
  finally:cancelled.append(True)
 result=run(work,store)
 assert result['status']=='in_progress';assert result['reason']=='call_deadline';assert cancelled==[True]


def test_ozon_posting_checkpoint_never_stores_customer_or_address(monkeypatch,tmp_path):
 from readonly_mcp.pulse_sources import collect_pulse
 from ozon_mcp import server
 store=BusinessStore(tmp_path/'business.sqlite3')
 async def native(spec,*,json_body):
  op=spec.operation_id
  if op=='ozon_analytics_data':
   row={'dimensions':[{'id':'10','name':'A'},{'id':'2026-11-16'}],'metrics':[1,10,20,10,1,0,0,0]}
   return {'ok':True,'data':{'result':{'data':[row] if not json_body['offset'] else [],'totals':row['metrics']}}}
  if op in ('ozon_fbo_list','ozon_fbs_list'):
   post=dict(posting_number='p-1',order_number='p',status='awaiting_deliver',created_at='2026-11-16T10:00:00Z',products=[{'sku':10,'quantity':1}],customer={'name':'fake-customer'},delivery_method={'address':'fake-address'})
   return {'ok':True,'data':dict(postings=[post] if op=='ozon_fbo_list' else [],cursor='',has_next=False)}
  assert op=='ozon_finance_accrual_by_day'
  return {'ok':True,'data':dict(accruals=[],last_id='')}
 monkeypatch.setattr(server.client,'call_spec',native)
 async def work():
  source=await collect_pulse('ozon',date(2026,11,16),date(2026,11,22),history_periods=4)
  return {'status':'saved','source':source}
 context={**CONTEXT,'market':'ozon','date_from':'2026-11-16','date_to':'2026-11-22'}
 result=asyncio.run(module.run_collection(context,{},work,lambda:None,store=store))
 assert result['status']=='saved'
 with store.connection() as db:payloads=''.join(r[0] for r in db.execute('SELECT payload FROM snapshots'))
 assert 'fake-customer' not in payloads;assert 'fake-address' not in payloads


def test_failed_product_mapping_response_is_not_frozen_in_resume_cache(monkeypatch,tmp_path):
 from readonly_mcp.profit_report import product_articles
 from ozon_mcp import server
 store=BusinessStore(tmp_path/'business.sqlite3');calls=[]
 async def native(spec,*,json_body):
  calls.append(1)
  if len(calls)==1:return {'ok':False,'error_type':'temporary'}
  return {'ok':True,'data':{'items':[{'sku':10,'offer_id':'a','sources':[]}]}}
 monkeypatch.setattr(server.client,'call_spec',native)
 async def work():
  try:return {'status':'saved','mapping':await product_articles([{'posting':{'products':[{'sku':10,'commission':{'sale_amount':'1'}}]}}])}
  except ValueError:return {'status':'unavailable'}
 assert run(work,store)['status']=='unavailable'
 assert run(work,store)['mapping']=={'10':'a'};assert calls==[1,1]


def test_rate_wait_callback_runs_only_for_uncached_read(tmp_path):
 import asyncio
 from readonly_mcp import collection
 from readonly_mcp.business_store import BusinessStore
 store=BusinessStore(tmp_path/'b.sqlite3');events=[]
 context=dict(market='wb',cabinet='shop',dataset='test_pacing_v1',date_from='2026-11-16',date_to='2026-11-22',date_basis='order_date',currency='RUB')
 async def pace():events.append('pace')
 async def fetch():events.append('fetch');return {'ok':True}
 async def work():
  await collection.read('key',fetch,before_fetch=pace)
  await collection.read('key',fetch,before_fetch=pace)
  return {'status':'saved'}
 asyncio.run(collection.run_collection(context,{},work,lambda:None,store=store))
 assert events==['pace','fetch']
