from copy import deepcopy
import pytest


def sample(metric='ordered_amount'):
 return dict(metric_id=metric,value='0',status='confirmed',context=dict(market='ozon',cabinet='shop',date_from='2026-11-16',date_to='2026-11-22',date_basis='order_date',currency='RUB',scope='cabinet'),
  source_refs=[dict(source='ozon_seller_api',market='ozon',cabinet='shop',record_type='snapshot',record_id=1,dataset='rnp_funnel_history_v1',date_from='2026-11-16',date_to='2026-11-22',date_basis='order_date',retrieved_at='2026-11-25T10:00:00Z',native_methods=['/v1/analytics/data'])],
  checks={'source_complete':'passed'})


def test_confirmed_zero_is_distinct_from_missing_and_requires_evidence():
 from readonly_mcp.dashboard_contract import MetricValue
 value=MetricValue.model_validate(sample()).model_dump(mode='json')
 assert value['value']=='0';assert value['status']=='confirmed'
 missing=sample();missing.update(value=None,status='unavailable',reason='source_unavailable',checks={})
 assert MetricValue.model_validate(missing).value is None
 for patch in [dict(value=None),dict(source_refs=[]),dict(status='unavailable'),dict(checks={'source_complete':'unknown'})]:
  with pytest.raises(ValueError):MetricValue.model_validate({**sample(),**patch})


def test_foreign_sources_cabinets_dates_and_bases_are_rejected():
 from readonly_mcp.dashboard_contract import MetricValue
 for patch in [dict(source='mpstats'),dict(cabinet='other'),dict(market='wb'),dict(date_from='2026-11-09',date_to='2026-11-15'),dict(date_basis='accrual_date'),dict(record_id=0),dict(retrieved_at='2026-11-25T10:00:00')]:
  data=sample();data['source_refs'][0].update(patch)
  with pytest.raises(ValueError):MetricValue.model_validate(data)
 for patch in [dict(value='NaN'),dict(value='Infinity'),dict(value='-1'),dict(value=0),dict(metric_id='does_not_exist')]:
  with pytest.raises(ValueError):MetricValue.model_validate({**sample(),**patch})


def test_reserved_profit_names_and_cashflow_bases_cannot_be_relabelled():
 from readonly_mcp.dashboard_contract import metric_definition,MetricValue
 assert metric_definition('gross_profit')['implementation']=='existing'
 assert 'return_recovery_complete' not in metric_definition('sold_cogs')['required_checks']
 assert metric_definition('operating_profit')['implementation']=='existing'
 assert metric_definition('marketplace_net')['formula']!=metric_definition('net_profit')['formula']
 assert metric_definition('payouts')['date_basis']['ozon']=='payout_date'
 data=sample('gross_profit');data['context']['date_basis']='accrual_date';data['source_refs'][0]['date_basis']='accrual_date'
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_metric_catalog_covers_dashboard_and_marks_gaps_without_fake_bindings():
 from readonly_mcp.dashboard_contract import metric_definitions,metric_definition
 definitions=metric_definitions();ids=[r['id'] for r in definitions]
 assert len(ids)==len(set(ids))
 assert set(['ordered_units','order_count','net_revenue','sold_cogs','gross_profit','operating_profit','net_profit','estimated_profit','margin_percent','roi_percent','average_order_value','average_ordered_unit_price','buyout_resolved_percent','advertising_stat_expense','advertising_financial_expense','drr_orders_percent','roas','available_stock','inventory_turnover_days','business_value'])<=set(ids)
 for row in definitions:
  assert row['formula'] and row['formula_version'] and row['date_basis']['wb'] and row['date_basis']['ozon']
  assert row['aggregation'] in ('sum','recompute_ratio','nonadditive','snapshot')
  assert bool(row['binding'])==(row['implementation']=='existing')
 assert metric_definition('order_count')['implementation']=='contract_only'
 assert metric_definition('average_order_value')['formula']!=metric_definition('average_ordered_unit_price')['formula']
 assert metric_definition('roi_percent')['implementation']=='contract_only'
 assert metric_definition('inventory_turnover_days')['implementation']=='contract_only'


def test_measurement_cannot_be_replaced_by_assumptions_or_foreign_datasets():
 from readonly_mcp.dashboard_contract import MetricValue
 data=sample();data['source_refs'][0]['role']='crosscheck'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data=sample();data['source_refs'][0]['dataset']='mpstats_report'
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_estimate_is_not_confirmed_and_integer_counts_are_not_fractional():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('ordered_units');data['value']='1.5'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data=sample('estimated_profit');data['context']['date_basis']='accrual_date';data['source_refs'][0].update(date_basis='accrual_date',dataset='financial_expenses_v1')
 data['checks']={key:'passed' for key in metric_definition('estimated_profit')['required_checks']}
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['status']='estimated';assert MetricValue.model_validate(data).status=='estimated'


def test_drr_accepts_explicit_numerator_basis_but_not_unlabelled_mixed_dates():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('drr_orders_percent');data['value']='10'
 data['checks']={k:'passed' for k in metric_definition('drr_orders_percent')['required_checks']}
 ad=deepcopy(data['source_refs'][0]);ad.update(dataset='advertising_raw_v1',role='numerator',date_basis='advert_stat_date')
 data['source_refs'].append(ad)
 assert MetricValue.model_validate(data).value=='10'
 data['source_refs'][1]['date_from']='2026-11-15'
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_stock_snapshot_needs_asof_and_cannot_be_summed_over_days():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('available_stock');data['context'].update(date_from='2026-11-25',date_to='2026-11-25',date_basis='stock_observation_time')
 data['source_refs'][0].update(dataset='inventory_sources_v1',date_from='2026-11-25',date_to='2026-11-25',date_basis='stock_observation_time')
 data['checks']={k:'passed' for k in metric_definition('available_stock')['required_checks']}
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['as_of']='2026-11-25T10:00:00Z'
 assert MetricValue.model_validate(data).value=='0'
 assert metric_definition('available_stock')['aggregation']=='snapshot'


def test_market_specific_metric_and_sku_shared_expenses_are_enforced():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('spp_percent');data['value']=None;data['status']='unavailable';data['reason']='missing'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['status']='not_applicable';assert MetricValue.model_validate(data).value is None
 data=sample('net_profit');data['context'].update(scope='sku',sku='10',date_basis='accrual_date')
 data['source_refs'][0].update(date_basis='accrual_date',dataset='financial_expenses_v1')
 data['checks']={k:'passed' for k in metric_definition('net_profit')['required_checks']}
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['checks']['shared_allocation_complete']='passed'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['checks']['shared_allocation_actual']='passed'
 assert MetricValue.model_validate(data).value=='0'


def test_public_methodology_exposes_contract_without_api_calls(monkeypatch):
 from readonly_mcp.methodology import explain_business_methodology
 result=explain_business_methodology(section='dashboard_contract')
 assert result['contract_version']=='dashboard_contract_v1'
 assert len(result['metrics'])>=45
 assert result['source_policy']=='native_mcp_and_confirmed_local_only'
 assert 'MetricContext' in result['value_schema']['$defs']
 assert 'formulas' in explain_business_methodology()


def test_existing_ad_metrics_require_explicit_scope_and_integer_facts():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 spec=metric_definition('ad_clicks');assert spec['implementation']=='existing'
 data=sample('ad_clicks');data['context']['date_basis']='advert_stat_date'
 data['source_refs'][0].update(date_basis='advert_stat_date',dataset='advertising_raw_v1')
 data['checks']={k:'passed' for k in spec['required_checks']}
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['context']['advertising_scope']='wb_fullstats'
 assert MetricValue.model_validate(data).value=='0'


def test_fractional_forecast_uses_past_training_not_fake_future_observations():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('forecast_ordered_units');data.update(value='42.5',status='estimated')
 data['context'].update(date_from='2026-11-26',date_to='2026-12-02',date_basis='forecast_window')
 data['source_refs'][0]['role']='training'
 data['checks']={k:'passed' for k in metric_definition('forecast_ordered_units')['required_checks']}
 assert MetricValue.model_validate(data).value=='42.5'
 data['source_refs'][0]['date_to']='2026-11-26'
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_freshness_requires_explicit_threshold():
 from readonly_mcp.dashboard_contract import MetricValue
 data=sample();data['freshness']='within_threshold'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data.update(age_seconds=60,freshness_threshold_seconds=120)
 assert MetricValue.model_validate(data).freshness=='within_threshold'
 data['age_seconds']=121
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['freshness']='stale';assert MetricValue.model_validate(data).freshness=='stale'


def test_native_evidence_cannot_be_an_input_revision():
 from readonly_mcp.dashboard_contract import MetricValue
 data=sample();data['source_refs'][0]['record_type']='input_revision'
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_dashboard_document_keeps_selected_period_and_cabinets_explicit():
 from readonly_mcp.dashboard_contract import DashboardData
 value=sample()
 data=dict(created_at='2026-11-26T10:00:00Z',date_from='2026-11-16',date_to='2026-11-22',cabinets={'ozon':'shop'},metrics=[value])
 assert DashboardData.model_validate(data).metrics[0].value=='0'
 with pytest.raises(ValueError):DashboardData.model_validate({**data,'metrics':[value,value]})
 with pytest.raises(ValueError):DashboardData.model_validate({**data,'cabinets':{'ozon':'other'}})
 with pytest.raises(ValueError):DashboardData.model_validate({**data,'date_from':'2026-11-09','date_to':'2026-11-15'})


def test_snapshot_clock_cannot_relabel_a_different_observation_day():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('available_stock');data['context'].update(date_from='2026-11-25',date_to='2026-11-25',date_basis='stock_observation_time')
 data['source_refs'][0].update(dataset='inventory_sources_v1',date_from='2026-11-25',date_to='2026-11-25',date_basis='stock_observation_time')
 data['checks']={k:'passed' for k in metric_definition('available_stock')['required_checks']}
 data['as_of']='2026-11-26T10:00:00Z'
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_filtered_totals_are_not_disguised_as_cabinet_totals():
 from readonly_mcp.dashboard_contract import MetricValue,DashboardData
 data=sample();data['context']['filters']={'skus':['10']}
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['context']['scope']='selection'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['checks']['filter_coverage_complete']='passed'
 assert MetricValue.model_validate(data).context.filters.skus==['10']
 root=dict(created_at='2026-11-26T10:00:00Z',date_from='2026-11-16',date_to='2026-11-22',cabinets={'ozon':'shop'},metrics=[data])
 with pytest.raises(ValueError):DashboardData.model_validate(root)
 root['filters']={'skus':['10']}
 assert DashboardData.model_validate(root).metrics[0].value=='0'


def test_dates_must_be_canonical_iso_for_identity_and_period_comparisons():
 from readonly_mcp.dashboard_contract import MetricValue
 data=sample()
 for target in [data['context'],data['source_refs'][0]]:target.update(date_from='20261116',date_to='20261122')
 with pytest.raises(ValueError):MetricValue.model_validate(data)


def test_filtered_full_advertising_needs_shared_allocation_coverage():
 from readonly_mcp.dashboard_contract import MetricValue,metric_definition
 data=sample('advertising_stat_expense')
 data['context'].update(scope='selection',filters={'skus':['10']},date_basis='advert_stat_date')
 data['source_refs'][0].update(dataset='advertising_raw_v1',date_basis='advert_stat_date')
 data['checks']={key:'passed' for key in metric_definition('advertising_stat_expense')['required_checks']}
 data['checks']['filter_coverage_complete']='passed'
 with pytest.raises(ValueError):MetricValue.model_validate(data)
 data['checks']['ad_allocation_complete']='passed'
 assert MetricValue.model_validate(data).value=='0'
