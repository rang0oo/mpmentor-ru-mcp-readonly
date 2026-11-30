from datetime import date
from decimal import Decimal
import pytest
from readonly_mcp.dashboard_alerts import AlertThresholds, evaluate_product


def facts():
    return dict(sku='10',article='a',period={'date_from':'2026-11-16','date_to':'2026-11-22'},
        revenue=Decimal(100),profit=Decimal(-5),logistics=Decimal(30),
        sold_units=Decimal(5),previous_sold_units=Decimal(20),orders=Decimal(20),
        ad_expense=Decimal(30),ordered_amount=Decimal(100),stock_available=Decimal(2),
        stock_observed_at='2026-11-25T15:00:00Z',stock_estimate_days=Decimal('0.7'),
        resolved_buyouts=Decimal(5),resolved_orders=Decimal(10),cohort_resolution_percent=Decimal(99),
        commission_share=Decimal(20),previous_commission_share=Decimal(10),
        deductions=Decimal(1000),previous_deductions=Decimal(0),sources={'finance':7})


def test_eight_rules_include_exact_evidence_period_and_action():
    rows=evaluate_product(facts(),AlertThresholds())
    assert len(rows)==8 and all(r['status']=='triggered' for r in rows)
    assert all(r['period']['date_from']=='2026-11-16' and r['action'] and r['evidence'] for r in rows)
    assert next(r for r in rows if r['rule']=='low_stock')['certainty']=='estimate'
    assert next(r for r in rows if r['rule']=='negative_profit')['evidence']['value']=='-5'


def test_unknown_is_not_zero_or_clear_and_cohort_must_be_resolved():
    data=facts();data.update(profit=None,ad_expense=None,cohort_resolution_percent=Decimal(50))
    result={r['rule']:r for r in evaluate_product(data,AlertThresholds())}
    for key in ['negative_profit','low_margin','high_drr','low_buyout']:
        assert result[key]['status']=='unknown' and result[key]['reason']


def test_custom_threshold_boundaries_and_minimum_sample():
    data=facts();data.update(profit=Decimal(0),previous_sold_units=Decimal(0),orders=Decimal(1))
    result={r['rule']:r for r in evaluate_product(data,AlertThresholds(max_logistics_share_percent='30'))}
    assert result['negative_profit']['status']=='clear'
    assert result['high_logistics']['status']=='clear'
    assert result['sales_decline']['status']=='unknown'
    assert result['high_drr']['status']=='unknown'
    with pytest.raises(ValueError):AlertThresholds(max_drr_percent='NaN')
    with pytest.raises(ValueError):AlertThresholds(low_margin_percent='-1')


def test_thresholds_are_cabinet_scoped_and_partial_update_preserves_settings(tmp_path):
    from readonly_mcp.business_store import BusinessStore
    from readonly_mcp.dashboard_alert_settings import save_thresholds,load_thresholds
    store=BusinessStore(tmp_path/'business.sqlite3')
    save_thresholds(store,'wb','a',AlertThresholds(max_drr_percent='35'))
    save_thresholds(store,'wb','a',AlertThresholds(stock_cover_days='12'))
    values,revision=load_thresholds(store,'wb','a')
    assert values.max_drr_percent==35 and values.stock_cover_days==12 and revision
    assert load_thresholds(store,'ozon','a')[1] is None
    assert load_thresholds(store,'wb','b')[0].max_drr_percent==20


def test_stale_future_stock_and_wrong_cabinet_comparison_are_not_signals(tmp_path):
    from datetime import datetime,timezone
    from test_dashboard_adapter import fixture,START,END
    from readonly_mcp.dashboard_sources import NativeBundle
    from readonly_mcp.dashboard_alert_facts import product_facts,analyze_alerts
    store,components,_=fixture(tmp_path)
    current=NativeBundle(store,'ozon','shop',START,END,components,'current')
    current.stock={'rows':[dict(sku='10',scheme='fbo',available=0)],'quality':{'primary_source_complete':True}}
    current.stock_observed_to=lambda:'2026-11-23T10:00:00Z'
    now=datetime(2026,11,26,12,tzinfo=timezone.utc)
    data=product_facts(current,None,'10','a',AlertThresholds(min_sample_units=1),now)
    assert data.get('stock_estimate_days') is None
    current.stock_observed_to=lambda:'2026-11-26T10:00:00Z'
    assert product_facts(current,None,'10','a',AlertThresholds(min_sample_units=1),now)['stock_estimate_days']==0
    other=NativeBundle(store,'ozon','other',START,END,components,'current')
    report=analyze_alerts(current,other,[{'sku':'10'}],AlertThresholds(),now)
    assert any(r['rule']=='sales_decline' for r in report['gaps'])
    current.stock_observed_to=lambda:'2026-11-27T10:00:00Z'
    assert product_facts(current,None,'10','a',AlertThresholds(min_sample_units=1),now).get('stock_estimate_days') is None
    current.stock_observed_to=lambda:'invalid'
    assert product_facts(current,None,'10','a',AlertThresholds(min_sample_units=1),now).get('stock_estimate_days') is None
