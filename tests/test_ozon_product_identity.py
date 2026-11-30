from ozon_mcp import server
from core.safety import infer_safety,check_gate


def test_markdown_lookup_is_read_but_discount_mutation_stays_blocked():
 lookup=server.catalog.get('ozon_get_markdown_info')
 assert lookup.path=='/v1/product/info/discounted'
 assert lookup.method=='POST';assert lookup.safety=='read'
 assert lookup.items_path=='items'
 assert infer_safety(lookup.method,lookup.safety)=='read'
 change=server.catalog.get('ozon_discount_update')
 assert change.safety=='write'
 assert check_gate(change.safety,confirm_write=False,i_understand_this_modifies_data=False) is not None


def catalog():
 return [dict(id=100,sku=10,offer_id='a',name='A',currency_code='RUB',is_discounted=False,is_archived=True,sources=[{'sku':10},{'sku':11}])]


def test_only_explicit_discount_link_and_owned_parent_confirm_a_duplicate():
 from readonly_mcp.ozon_identity import resolve_identities
 records=resolve_identities(['10','20'],catalog(),[dict(discounted_sku=20,sku=10,condition='Новый',shortage='Некомплект')],'2026-11-25T10:00:00Z')
 assert records['20']['status']=='confirmed';assert records['20']['kind']=='discounted'
 assert records['20']['parent_sku']=='10';assert records['20']['parent_article']=='a'
 assert records['20']['condition']['shortage']=='Некомплект'
 assert records['20']['inherit_parent_cost'] is False
 assert records['10']['is_archived'] is True


def test_names_or_model_similarity_never_link_unknown_skus():
 from readonly_mcp.ozon_identity import resolve_identities
 records=resolve_identities(['20'],catalog(),[],'2026-11-25T10:00:00Z')
 assert records['20']['status']=='unresolved';assert records['20']['parent_sku'] is None


def test_parent_without_owned_catalog_evidence_is_not_automatically_grouped():
 from readonly_mcp.ozon_identity import resolve_identities
 records=resolve_identities(['20'],[],[dict(discounted_sku=20,sku=10)],'2026-11-25T10:00:00Z')
 assert records['20']['status']=='unresolved'
 assert records['20']['candidate_parent_sku']=='10'


def test_native_source_variant_is_not_labelled_discounted():
 from readonly_mcp.ozon_identity import resolve_identities
 records=resolve_identities(['11'],catalog(),[],'2026-11-25T10:00:00Z')
 assert records['11']['kind']=='source_variant';assert records['11']['parent_sku']=='10'


def test_self_links_conflicting_responses_and_cross_product_source_collision_are_rejected():
 import pytest
 from readonly_mcp.ozon_identity import resolve_identities
 for links in ([dict(discounted_sku=20,sku=20)],[dict(discounted_sku=20,sku=10),dict(discounted_sku=20,sku=11)]):
  with pytest.raises(ValueError):resolve_identities(['20'],catalog(),links,'2026-11-25T10:00:00Z')
 conflict=catalog()+[dict(id=200,sku=30,offer_id='b',currency_code='RUB',is_discounted=False,sources=[{'sku':11}])]
 with pytest.raises(ValueError):resolve_identities(['11'],conflict,[],'2026-11-25T10:00:00Z')


def test_registry_preserves_missing_links_conflicts_and_cabinet_isolation(tmp_path):
 from readonly_mcp.ozon_identity import IdentityRegistry,resolve_identities
 from readonly_mcp.business_store import BusinessStore
 store=BusinessStore(tmp_path/'business.sqlite3');registry=IdentityRegistry(store,'a')
 first=resolve_identities(['20'],catalog(),[dict(discounted_sku=20,sku=10)],'2026-11-25T10:00:00Z')
 registry.save(first)
 missing=resolve_identities(['20'],[],[],'2026-11-25T11:00:00Z')
 saved=registry.save(missing)
 assert saved['20']['parent_sku']=='10';assert saved['20']['verification']=='saved_not_reverified'
 changed={**first['20'],'parent_sku':'30','observed_at':'2026-11-25T12:00:00Z'}
 saved=registry.save({'20':changed})
 assert saved['20']['status']=='conflict';assert saved['20']['parent_sku'] is None
 assert registry.save(missing)['20']['candidate_parents']==['10','30']
 assert IdentityRegistry(store,'b').load()=={}
 assert store.settings('ozon','a','2026-11-25')['costs']=={}


def test_collector_resolves_missing_discount_sku_and_saved_is_offline(tmp_path,monkeypatch):
 import asyncio
 from readonly_mcp import ozon_identity_report as report
 from readonly_mcp.business_store import BusinessStore
 from ozon_mcp import server
 monkeypatch.setattr(report,'BusinessStore',lambda:BusinessStore(tmp_path/'business.sqlite3'))
 monkeypatch.setattr(report,'active_cabinet',lambda market:'a')
 calls=[]
 async def native(spec,**kwargs):
  calls.append(spec.path)
  return {'ok':True,'data':{'items':([dict(discounted_sku=20,sku=10,shortage='Некомплект')] if 'discounted' in spec.path else catalog())}}
 monkeypatch.setattr(server.client,'call_spec',native)
 result=asyncio.run(report.ozon_product_identity('refresh',['10','20']))
 assert result['records']['20']['parent_sku']=='10';assert len(calls)==2
 calls.clear()
 saved=asyncio.run(report.ozon_product_identity('saved'))
 assert saved['records']['20']['condition']['shortage']=='Некомплект';assert calls==[]


def test_family_view_preserves_actual_discount_orders_and_original_rows():
 from readonly_mcp.ozon_identity import attach_identities,resolve_identities
 records=resolve_identities(['10','20'],catalog(),[dict(discounted_sku=20,sku=10)],'2026-11-25T10:00:00Z')
 report={'products':[{'sku':'10','funnel':{'ordered_units':'94','ordered_rub':'20210'}},
                     {'sku':'20','funnel':{'ordered_units':'1','ordered_rub':'107'}}]}
 attach_identities(report,records)
 assert len(report['products'])==2
 family=report['product_families'][0]
 assert family['ordered_units']=='95';assert family['ordered_rub']=='20317'
 assert family['discounted_skus']==['20'];assert family['cost_inheritance'] is False


def test_discount_cost_question_requires_exact_sku_and_date_coverage(tmp_path):
 from readonly_mcp.ozon_identity_report import add_discount_cost_questions
 from readonly_mcp.business_store import BusinessStore
 store=BusinessStore(tmp_path/'business.sqlite3')
 store.save_settings('ozon','a',costs=[dict(article='a',amount='40',effective_from='2026-01-01')])
 row=dict(sku='20',identity=dict(status='confirmed',kind='discounted',parent_sku='10',parent_article='a',condition={'shortage':'Некомплект'}),funnel={'ordered_units':'1'})
 report=dict(context={'date_from':'2026-11-16','date_to':'2026-11-22'},products=[row],profit_questions=[])
 add_discount_cost_questions(report,store,'a')
 assert report['profit_questions'][0]['sku']=='20'
 assert report['profit_questions'][0]['missing_from']=='2026-11-16'
 store.save_settings('ozon','a',costs=[dict(article='a — уценка 20',sku='20',amount='0',effective_from='2026-11-18')])
 add_discount_cost_questions(report,store,'a')
 assert report['profit_questions'][0]['missing_to']=='2026-11-17'
 store.save_settings('ozon','a',costs=[dict(article='a — уценка 20',sku='20',amount='0',effective_from='2026-01-01')])
 add_discount_cost_questions(report,store,'a')
 assert report['profit_questions']==[]
 assert row['discounted_cost_input']['status']=='available_for_period'


def test_family_expenses_use_actual_amounts_and_unknown_is_not_zero():
 from readonly_mcp.ozon_identity import attach_identities,resolve_identities
 records=resolve_identities(['10','20'],catalog(),[dict(discounted_sku=20,sku=10)],'2026-11-25T10:00:00Z')
 rows=[dict(sku='10',funnel={'ordered_units':'94','ordered_rub':'20210'},advertising={'expense_rub':'1000','direct_expense_rub':'1000'},
            profit={'revenue':'19000','marketplace_net':'9000','sold_cogs':'2000','cost_complete':True}),
       dict(sku='20',funnel={'ordered_units':'1','ordered_rub':'107'},advertising={'expense_rub':'2','direct_expense_rub':'2'},
            profit={'revenue':'107','marketplace_net':'50','sold_cogs':'0','cost_complete':False})]
 report={'products':rows};attach_identities(report,records);family=report['product_families'][0]
 assert family['advertising']['expense_rub']=='1002'
 assert family['financial_net_sales_rub']=='19107'
 assert family['sold_cogs_rub'] is None
 rows[1]['advertising']['expense_rub']=None
 attach_identities(report,records)
 assert report['product_families'][0]['advertising']['expense_rub'] is None
 assert report['product_families'][0]['advertising']['direct_expense_rub']=='1002'
