from datetime import date
from types import SimpleNamespace
from readonly_mcp.dashboard_details import advertising_view


def bundle():
    return SimpleNamespace(start=date(2026,11,16),end=date(2026,11,22),records={'ad_raw':({'id':7}, {})},
        ad={'summary':{'control_complete':True,'control_reconciliation_complete':True,'allocation_complete':False},
            'campaigns':[{'campaign_id':'1','control_expense_rub':'10','reconciled':True,'allocation_complete':False}],
            'products':[{'sku':'10','direct_expense_rub':'8','expense_rub':None,'metrics_by_scope':{'direct':{'views':'100','clicks':'4','ctr_percent':4,'cpc_rub':'2'}}}],
            'fragments':[{'campaign_id':'1','scope':'direct','days':[{'date':'2026-11-16','expense_rub':'8','sku':'10'}]}]})


def test_ads_preserve_direct_scope_and_daily_gaps():
    result=advertising_view(bundle())
    assert result['products'][0]['expense_rub'] is None
    assert result['products'][0]['direct_expense_rub']=='8'
    assert result['products'][0]['metrics_by_scope']['direct']['views']=='100'
    assert result['days'][0]['expense_rub']=='8'
    assert result['allocation_complete'] is False


def test_foreign_or_missing_raw_cannot_expose_ads():
    b=bundle();b.records={}
    assert advertising_view(b)['status']=='unavailable'
