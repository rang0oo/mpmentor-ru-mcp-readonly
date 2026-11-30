import asyncio,json
from datetime import date
from pathlib import Path
from readonly_mcp.business_store import BusinessStore

START=date(2026,11,16);END=date(2026,11,22)


def setup(monkeypatch,tmp_path):
 from readonly_mcp import inventory_report as module
 monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path));monkeypatch.setattr(module,'active_cabinet',lambda market:'shop')
 store=BusinessStore();context=module.report_context('ozon','shop',START,END)
 rnp=dict(context={**context,'dataset':'full_rnp_v1','date_basis':'see_components'},status='saved_partial',products=[dict(sku='10',funnel={'ordered_units':'14','ordered_rub':'140'},profit=None,identity={'status':'confirmed','kind':'standard'})],component_snapshot_ids={})
 store.save_snapshot(rnp['context'],rnp,complete=True)
 from readonly_mcp.ozon_identity import IdentityRegistry,resolve_identities
 IdentityRegistry(store,'shop').save(resolve_identities(['10'],[dict(id=100,sku=10,offer_id='a',currency_code='RUB',is_discounted=False)],[],'2026-11-25T10:00:00Z'))
 async def source(market):return {'rows':[dict(sku='10',scheme='fbo',available=3,reserved=2)],'raw':[], 'observed_from':'2026-11-25T10:00:00Z','observed_to':'2026-11-25T10:00:00Z','quality':{}}
 monkeypatch.setattr(module,'collect_inventory',source)
 return module


def test_refresh_saved_assemble_and_export_keep_api_separate(monkeypatch,tmp_path):
 module=setup(monkeypatch,tmp_path)
 def call(action,**kwargs):return asyncio.run(module.business_inventory(action,'ozon',START,END,**kwargs))
 result=call('refresh');assert result['products'][0]['available_primary']==3
 async def denied(*a,**kw):raise AssertionError('API forbidden')
 monkeypatch.setattr(module,'collect_inventory',denied)
 assert call('saved')['products']==result['products']
 assert call('assemble')['products'][0]['calendar_daily_orders']=='2'
 path=Path(call('export')['path']);assert path.stat().st_mode&0o777==0o600
 assert json.loads(path.read_text())['products']==result['products']


def test_user_settings_are_cabinet_scoped_and_chat_input_drives_plan(monkeypatch,tmp_path):
 module=setup(monkeypatch,tmp_path)
 def call(action,**kwargs):return asyncio.run(module.business_inventory(action,'ozon',START,END,**kwargs))
 call('refresh')
 setting=module.PlanningInput(sku='10',daily_demand='2',lead_days=3,review_days=7,safety_days=1,pack_size=6,incoming=[],incoming_complete=True)
 assert call('save_settings',planning=[setting])['status']=='settings_saved'
 assert call('assemble')['products'][0]['plan']['recommended_units']==24
 monkeypatch.setattr(module,'active_cabinet',lambda market:'other')
 assert call('settings')['settings']=={}


def test_create_warehouse_operation_remains_write_gated():
 from wb_mcp import server
 assert server.catalog.get('wb_post_api_warehouses').safety=='write'
 assert server.catalog.get('wb_fbs_warehouses').method=='GET'


def test_ozon_legacy_cursor_argument_uses_current_native_cursor(monkeypatch):
 from ozon_mcp import server
 seen=[]
 async def native(spec,**kwargs):seen.append(kwargs['json_body']);return {'ok':True,'data':{'items':[]}}
 monkeypatch.setattr(server.client,'call_spec',native)
 asyncio.run(server.ozon_get_stocks(last_id='next'))
 assert seen[0]['cursor']=='next';assert 'last_id' not in seen[0]


def test_inventory_html_escapes_external_names_and_has_accessible_filter():
 from readonly_mcp.inventory_dashboard import render_dashboard
 report=dict(market='ozon',cabinet='<script>bad()</script>',date_from='2026-11-16',date_to='2026-11-22',stock_observed_to='2026-11-25T10:00:00Z',products=[],questions=[],warnings=[],abc_revenue_status='unavailable_incomplete_revenue',abc_profit_status='unavailable_incomplete_profit')
 page=render_dashboard(report)
 assert '<script>bad()</script>' not in page
 assert '&lt;script&gt;bad()&lt;/script&gt;' in page
 assert '<label' in page and 'aria-live' in page
 assert 'https://' not in page


def test_failed_source_keeps_previous_report(monkeypatch,tmp_path):
 module=setup(monkeypatch,tmp_path)
 def call(action):return asyncio.run(module.business_inventory(action,'ozon',START,END))
 first=call('refresh')
 async def invalid(*args):raise ValueError('Invalid stock response')
 monkeypatch.setattr(module,'collect_inventory',invalid)
 assert call('refresh')['status']=='source_unavailable'
 assert call('saved')['snapshot_id']==first['snapshot_id']
