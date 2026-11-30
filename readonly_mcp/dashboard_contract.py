"""Strict value envelope for the future dashboard. No fetching, storage or invented values."""
from datetime import date,timedelta,timezone
from decimal import Decimal,InvalidOperation
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from readonly_mcp.marketplace_time import parse_timestamp
from readonly_mcp.dashboard_metrics import VERSION,metric_definition,metric_definitions

NATIVE_DATASETS={'rnp_funnel_raw_v1','rnp_funnel_history_v1','financial_expenses_raw_v1','financial_expenses_v1','advertising_raw_v1','advertising_report_v1','inventory_sources_v1','profit_product_mapping_v1'}
LOCAL_DATASETS={'valuation_inputs_v1','business_settings','profit_inputs_v1','inventory_planning_v1','business_import_v1'}


def parse_day(value):
    day=date.fromisoformat(value)
    if day.isoformat()!=value:raise ValueError('Date identity must use canonical YYYY-MM-DD')
    return day


class StrictModel(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)


class MetricFilters(StrictModel):
    brands:list[str]=Field(default_factory=list)
    seller_articles:list[str]=Field(default_factory=list)
    skus:list[str]=Field(default_factory=list)

    def active(self):return bool(self.brands or self.seller_articles or self.skus)

    @model_validator(mode='after')
    def validate_filters(self):
        from readonly_mcp.ozon_identity import identifier
        for values in (self.brands,self.seller_articles,self.skus):
            if len(values)!=len(set(values)) or any(not v.strip() for v in values):raise ValueError('Empty or duplicate filter identity')
        for sku in self.skus:identifier(sku)
        return self


class MetricContext(StrictModel):
    market:Literal['wb','ozon']
    cabinet:str=Field(min_length=1)
    date_from:str
    date_to:str
    date_basis:str
    currency:Literal['RUB']='RUB'
    scope:Literal['cabinet','selection','sku','campaign','warehouse','day']='cabinet'
    sku:str|None=None
    campaign_id:str|None=None
    warehouse_id:str|None=None
    advertising_scope:str|None=None
    filters:MetricFilters=Field(default_factory=MetricFilters)

    @model_validator(mode='after')
    def validate_context(self):
        if not self.cabinet.strip() or parse_day(self.date_from)>parse_day(self.date_to):raise ValueError('Invalid metric context')
        if self.filters.active()!=(self.scope=='selection'):raise ValueError('Filtered values require explicit selection scope')
        if self.scope=='sku' and not self.sku:raise ValueError('SKU scope requires SKU')
        if self.scope=='campaign' and not self.campaign_id:raise ValueError('Campaign scope requires campaign ID')
        if self.scope=='warehouse' and not self.warehouse_id:raise ValueError('Warehouse scope requires warehouse ID')
        if self.scope=='day' and self.date_from!=self.date_to:raise ValueError('Day grain requires one day')
        if self.scope=='cabinet' and any((self.sku,self.campaign_id,self.warehouse_id)):raise ValueError('Cabinet value cannot carry a narrower scope')
        return self


class SourceRef(StrictModel):
    source:Literal['wb_seller_api','ozon_seller_api','ozon_performance_api','local_user','local_import']
    market:Literal['wb','ozon']
    cabinet:str=Field(min_length=1)
    record_type:Literal['snapshot','input_revision','import_record']
    record_id:int=Field(ge=1)
    dataset:str=Field(min_length=1)
    date_from:str
    date_to:str
    date_basis:str
    retrieved_at:str
    stored_at:str|None=None
    role:Literal['measurement','numerator','denominator','training','assumption','crosscheck']='measurement'
    native_methods:list[str]=Field(default_factory=list)
    user_confirmed:bool=False

    @model_validator(mode='after')
    def validate_source(self):
        parse_timestamp(self.retrieved_at)
        if self.stored_at is not None:parse_timestamp(self.stored_at)
        if not self.cabinet.strip() or parse_day(self.date_from)>parse_day(self.date_to):raise ValueError('Invalid source period')
        if self.source=='wb_seller_api' and self.market!='wb':raise ValueError('WB source market mismatch')
        if self.source.startswith('ozon_') and self.market!='ozon':raise ValueError('Ozon source market mismatch')
        allowed=LOCAL_DATASETS if self.source in ('local_user','local_import') else NATIVE_DATASETS
        if self.dataset not in allowed:raise ValueError('Unapproved source dataset')
        if self.source in ('local_user','local_import'):
            if not self.user_confirmed:raise ValueError('Local inputs require user confirmation')
        elif self.record_type!='snapshot':raise ValueError('Native evidence requires a snapshot record')
        elif not self.native_methods or any(not p.startswith('/') for p in self.native_methods):raise ValueError('Native source requires exact API methods')
        return self


class MetricValue(StrictModel):
    contract_version:Literal['dashboard_contract_v1']=VERSION
    metric_id:str
    formula_version:Literal['1']='1'
    value:str|None=None
    status:Literal['confirmed','estimated','partial','unavailable','needs_input','not_applicable']
    context:MetricContext
    source_refs:list[SourceRef]=Field(default_factory=list)
    checks:dict[str,Literal['passed','failed','unknown']]=Field(default_factory=dict)
    missing_inputs:list[str]=Field(default_factory=list)
    reason:str|None=None
    as_of:str|None=None
    as_of_precision:Literal['timestamp','day']='timestamp'
    freshness:Literal['unknown','within_threshold','stale']='unknown'
    age_seconds:int|None=Field(default=None,ge=0)
    freshness_threshold_seconds:int|None=Field(default=None,ge=0)

    @model_validator(mode='after')
    def validate_metric(self):
        spec=metric_definition(self.metric_id)
        if self.context.market not in spec['markets'] and self.status!='not_applicable':raise ValueError('Metric is not applicable to this marketplace')
        if self.context.date_basis!=spec['date_basis'][self.context.market]:raise ValueError('Metric date basis mismatch')
        if self.as_of is not None:
            if self.as_of_precision=='day':
                if self.context.date_basis!='balance_at':raise ValueError('Day precision is only valid for user balance dates')
                stamp=parse_timestamp(str(date.fromisoformat(self.as_of))+'T00:00:00+03:00')
            else:stamp=parse_timestamp(self.as_of)
            if self.context.date_basis in ('stock_observation_time','balance_at'):
                day=stamp.astimezone(timezone(timedelta(hours=3))).date().isoformat()
                if self.context.date_from!=day or self.context.date_to!=day:raise ValueError('Snapshot clock does not match the stated observation day')
        if self.freshness!='unknown':
            if self.age_seconds is None or self.freshness_threshold_seconds is None:raise ValueError('Freshness requires an explicit age and threshold')
            stale=self.age_seconds>self.freshness_threshold_seconds
            if stale!=(self.freshness=='stale'):raise ValueError('Freshness contradicts the threshold')
        if spec['date_basis'][self.context.market] in ('stock_observation_time','balance_at') and self.status in ('confirmed','estimated') and self.as_of is None:raise ValueError('Stock and balance metrics require an explicit as_of')
        for ref in self.source_refs:
            if (ref.market,ref.cabinet)!=(self.context.market,self.context.cabinet):raise ValueError('Source cabinet mismatch')
            if ref.role in ('numerator','denominator'):
                component=spec.get('component_bases',{}).get(ref.role)
                if not component or ref.date_basis not in component['bases']:raise ValueError('Undeclared numerator/denominator basis')
                if component['window']=='same' and (ref.date_from,ref.date_to)!=(self.context.date_from,self.context.date_to):raise ValueError('Ratio component window mismatch')
                if component['window']=='historical' and ref.date_to>=self.context.date_from:raise ValueError('Historical demand must precede stock observation')
            if ref.role=='training':
                if spec['kind'] not in ('forecast','estimate') or ref.date_to>=self.context.date_from:raise ValueError('Training must precede an explicit forecast/estimate horizon')
            if ref.role=='assumption' and ref.source not in ('local_user','local_import'):raise ValueError('Assumptions require confirmed user inputs')
            if ref.role=='measurement' and (ref.date_from,ref.date_to,ref.date_basis)!=(self.context.date_from,self.context.date_to,self.context.date_basis):raise ValueError('Measurement period or basis mismatch')
        usable=self.status in ('confirmed','estimated')
        if not usable:
            if self.value is not None or not (self.reason or self.missing_inputs):raise ValueError('Unavailable metrics need a reason and cannot pretend to have a full value')
            return self
        if self.context.scope in ('sku','selection') and self.metric_id in ('net_profit','profit_before_tax','margin_percent') and (self.checks.get('shared_allocation_complete')!='passed' or self.checks.get('shared_allocation_actual')!='passed'):raise ValueError('SKU full profit requires complete explicit shared allocation')
        if self.context.scope=='selection' and self.checks.get('filter_coverage_complete')!='passed':raise ValueError('Filtered metric requires complete verified filter coverage')
        if spec['requires_ad_scope'] and not self.context.advertising_scope:raise ValueError('Advertising metric requires an explicit selected scope')
        if self.context.scope in ('sku','selection') and self.metric_id in ('advertising_stat_expense','drr_orders_percent') and self.checks.get('ad_allocation_complete')!='passed':raise ValueError('Full SKU advertising requires complete allocation')
        if spec['implementation']=='contract_only':raise ValueError('Contract-only metric has no implemented adapter')
        if spec['kind']=='forecast':
            if not any(ref.role=='training' for ref in self.source_refs):raise ValueError('Forecast requires dated training evidence')
        elif not any(ref.role=='measurement' for ref in self.source_refs):raise ValueError('Usable metric requires measurement evidence')
        if self.value is None or not self.source_refs or self.missing_inputs:raise ValueError('Usable metric requires value and evidence without missing inputs')
        if any(self.checks.get(key)!='passed' for key in spec['required_checks']):raise ValueError('Metric completeness checks failed or absent')
        try:number=Decimal(self.value)
        except InvalidOperation:raise ValueError('Metric value must be a finite decimal string') from None
        if spec['unit'] in ('units','orders','clicks','impressions') and (spec['kind'] not in ('forecast','estimate') or self.metric_id=='supply_recommended_units') and number!=number.to_integral_value():raise ValueError('Counter must be integral')
        if not number.is_finite() or (number<0 and not spec['signed']):raise ValueError('Invalid metric amount')
        if spec['kind'] in ('forecast','estimate') and self.status!='estimated':raise ValueError('Forecast or estimate cannot be confirmed fact')
        if spec['kind'] not in ('forecast','estimate') and self.status=='estimated':raise ValueError('Use an explicitly defined estimated metric')
        return self


def dashboard_data_contract():
    definitions=metric_definitions()
    return dict(contract_version=VERSION,defined_on='2026-11-26',
        source_policy='native_mcp_and_confirmed_local_only',metrics=definitions,
        value_schema=MetricValue.model_json_schema(),snapshot_schema=DashboardData.model_json_schema(),
        gaps=[r['id'] for r in definitions if r['implementation']=='contract_only'],
        source_capabilities=[
            dict(component='business_rnp',max_period_days=31,dates='orders/cohorts; finance dates separate',history_periods=[4,12],quality='funnel/cohort/history completeness; no pending preview as final'),
            dict(component='business_expenses',max_period_days=31,dates={'wb':'rrDate','ozon':'accrual_date'},quality='independent reconciliation, complete classified breakdown, provisional flags and exact raw snapshot'),
            dict(component='business_profit',max_period_days=31,quality='exact finance snapshot + dated SKU costs + confirmed recovery/expenses/taxes; estimate separate'),
            dict(component='business_advertising',max_period_days=31,quality='control vs SKU allocation; explicit scope/attribution; asynchronous report UUID'),
            dict(component='business_inventory',max_period_days=31,quality='current snapshots, separate schemes, explicit demand window; historical stock unknown',note='Standalone arithmetic allows longer periods; current RNP dependency restricts integrated report to 31 days.')],
        rules=[
            'Source refs carry exact local record IDs. Schema validation does not prove a record exists or that asserted checks are true; the orchestrator must resolve and verify them.',
            'A binding describes an existing source field, not a completed dashboard adapter. New unified orchestration is the next stage.',
            'No sums of payouts, accruals, order amounts and revenue into a single financial total.',
            'Native ledger effects: income positive, expenses negative. Display cost = minus classified signed effect; credits retain their sign.',
            'Gross profit excludes marketplace expenses by explicit management policy. Operating profit needs operating/nonoperating classification and is currently unavailable.',
            'Confirmed management profit is not a statutory accounting statement or certified tax declaration.',
            'No adding advertising statistics or financial bridge comparison totals to the expense ledger.',
            'Ratios recomputed from summed numerators/denominators; snapshots never summed over dates; unique orders not summed over overlapping SKUs.',
            'Partial/unavailable means value=null with reason or missing inputs; known zero needs complete evidence.',
            'Filters do not erase shared expenses; full SKU profit requires explicit complete allocation.',
            'WB and Ozon contexts remain separate; mixed currencies and unresolved identities are not silently combined.',
            'Each source block has observed time; no default stale threshold or fabricated confidence percent.',
            'Refresh on demand only; saved/export/contract inspection are offline; no background collection.'])


class PeriodWindow(StrictModel):
    date_from:str
    date_to:str

    @model_validator(mode='after')
    def validate_period(self):
        if parse_day(self.date_from)>parse_day(self.date_to):raise ValueError('Reversed dashboard period')
        return self


class DashboardData(PeriodWindow):
    contract_version:Literal['dashboard_contract_v1']=VERSION
    created_at:str
    cabinets:dict[Literal['wb','ozon'],str]
    metrics:list[MetricValue]
    comparison_period:PeriodWindow|None=None
    filters:MetricFilters=Field(default_factory=MetricFilters)

    @model_validator(mode='after')
    def validate_document(self):
        created=parse_timestamp(self.created_at)
        if not self.cabinets or any(not name.strip() for name in self.cabinets.values()):raise ValueError('Dashboard needs explicit cabinet scope')
        periods={(self.date_from,self.date_to)}
        if self.comparison_period:
            previous=self.comparison_period
            if parse_day(previous.date_to)>=parse_day(self.date_from):raise ValueError('Comparison must precede selected period')
            if parse_day(previous.date_to)-parse_day(previous.date_from)!=parse_day(self.date_to)-parse_day(self.date_from):raise ValueError('Comparison needs equal calendar length')
            periods.add((previous.date_from,previous.date_to))
        seen=set()
        for value in self.metrics:
            ctx=value.context
            if self.cabinets.get(ctx.market)!=ctx.cabinet:raise ValueError('Metric belongs to another selected cabinet')
            if ctx.scope=='selection' and ctx.filters!=self.filters:raise ValueError('Metric filters differ from dashboard selection')
            spec=metric_definition(value.metric_id)
            if ctx.date_basis not in ('stock_observation_time','balance_at') and spec['kind']!='forecast' and (ctx.date_from,ctx.date_to) not in periods:raise ValueError('Metric period outside dashboard selection')
            if value.as_of is not None and (date.fromisoformat(value.as_of)>created.astimezone(timezone(timedelta(hours=3))).date() if value.as_of_precision=='day' else parse_timestamp(value.as_of)>created):raise ValueError('Observation cannot be later than dashboard creation')
            key=(value.metric_id,ctx.model_dump_json())
            if key in seen:raise ValueError('Duplicate metric identity in dashboard')
            seen.add(key)
        return self
