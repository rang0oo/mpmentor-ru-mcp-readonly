"""Advertising statistics reconciliation. Never merged with financial expense ledgers."""
from datetime import date
from decimal import Decimal
from readonly_mcp.ozon_advertising import csv_rows,decimal_cell
from readonly_mcp.rnp_economics import percent
from readonly_mcp.expense_ledger import number

from readonly_mcp.wb_advertising_reconciliation import hierarchy

ZERO=Decimal(0)


def parse_ozon_expenses(text,start,end):
    campaigns={};days=[];seen=set()
    for row in csv_rows(text,'ID'):
        day=date.fromisoformat(row['Дата']);campaign=row['ID']
        if not start<=day<=end or not campaign.isdigit() or (day,campaign) in seen:
            raise ValueError('Invalid or repeated Ozon expense control')
        seen.add((day,campaign));value=decimal_cell(row['Расход'])
        campaigns[campaign]=campaigns.get(campaign,ZERO)+value
        days.append(dict(date=str(day),campaign_id=campaign,expense_rub=str(value),
            bonus_expense_rub=str(decimal_cell(row['Расход бонусов'])),
            subscription_expense_rub=str(decimal_cell(row['Расход с абонентского счета']))))
    return dict(campaigns={k:str(v) for k,v in campaigns.items()},days=days)


def parse_wb_stats(campaigns,start,end):
    result=[];seen=set()
    for campaign in campaigns:
        identifier=str(campaign['advertId'])
        if identifier in seen or campaign['currency']!='RUB':raise ValueError('Invalid WB campaign')
        seen.add(identifier);products={};days=[];keys=set()
        fields={'expense_rub':'sum','views':'views','clicks':'clicks','carts':'atbs',
                'attributed_units':'shks','attributed_orders':'orders','attributed_revenue_rub':'sum_price'}
        for day in campaign['days']:
            stamp=day['date'][:10]
            if not start<=date.fromisoformat(stamp)<=end:raise ValueError('WB statistics outside period')
            for app in day['apps']:
                for row in app['nms']:
                    sku=str(row['nmId']);key=(stamp,app['appType'],sku)
                    if not sku.isdigit() or sku=='0' or key in keys:raise ValueError('Invalid or duplicate WB SKU statistics')
                    keys.add(key)
                    values={k:number(row.get(field)) for k,field in fields.items()}
                    if any(v<0 or v!=v.to_integral_value() for k,v in values.items() if k not in ('expense_rub','attributed_revenue_rub')):
                        raise ValueError('Invalid WB advertising counter')
                    target=products.setdefault(sku,{k:ZERO for k in fields})
                    for k,v in values.items():target[k]+=v
                    days.append(dict(date=stamp,platform=app['appType'],sku=sku,**{k:str(v) for k,v in values.items()}))
        rows=[]
        for sku,item in products.items():
            rows.append(dict(sku=sku,**{k:str(v) for k,v in item.items()},
                             ctr_percent=percent(item['clicks'],item['views']),
                             cpc_rub=str(item['expense_rub']/item['clicks']) if item['clicks'] else None,
                             cpo_rub=str(item['expense_rub']/item['attributed_orders']) if item['attributed_orders'] else None))
        total=number(campaign['sum']);allocated=sum((number(r['expense_rub']) for r in rows),ZERO)
        result.append(dict(campaign_id=identifier,scope='wb_fullstats',expense_rub=str(total),products=rows,days=days,
            component_difference_rub=str(total-allocated),source_reconciliation=hierarchy(campaign)))
    return result


def reconcile_advertising(controls,fragments,bases,control_complete,*,bases_complete=False):
    controls={str(k):number(v) for k,v in controls.items()}
    products={};campaigns=[];seen=set();details={};statistics={}
    for fragment in fragments:
        identifier=str(fragment['campaign_id'])
        if identifier not in controls or identifier in seen:
            raise ValueError('Unknown or duplicate campaign fragment')
        seen.add(identifier);detail=number(fragment['expense_rub']);allocated=ZERO
        sku_seen=set()
        for row in fragment['products']:
            sku=row['sku']
            if not isinstance(sku,str) or not sku.isdigit() or sku=='0' or sku in sku_seen:
                raise ValueError('Invalid or duplicate advertising SKU')
            sku_seen.add(sku);value=number(row['expense_rub']);allocated+=value
            products[sku]=products.get(sku,ZERO)+value
            stats=statistics.setdefault(sku,{}).setdefault(fragment['scope'],{})
            for field in ('expense_rub','views','clicks','carts','attributed_units','attributed_orders','attributed_revenue_rub'):
                if row.get(field) is None:stats[field]=None
                elif field not in stats or stats[field] is not None:
                    stats[field]=stats.get(field,ZERO)+number(row[field])
        component_delta=fragment.get('component_difference_rub')
        if component_delta is not None and number(component_delta)!=detail-allocated:
            raise ValueError('Reported component difference does not conserve source total')
        details[identifier]=dict(aggregate_delta=fragment.get('reported_aggregate_difference_rub'),aggregation_basis=fragment.get('aggregation_basis'),component_delta=number(component_delta) if component_delta is not None else None,detail=detail,allocated=allocated,scope=fragment['scope'],
            hierarchy=fragment.get('source_reconciliation'),shared_scope=fragment.get('shared_scope',False),statistics=fragment.get('metrics'))
    allocation_complete=bool(control_complete)
    reconciled_complete=bool(control_complete);shared=ZERO;unmatched=ZERO;component_differences=ZERO;component_absolute=ZERO;component_campaigns=0;hierarchy_differences=0
    for identifier,value in controls.items():
        item=details.get(identifier);detail=item['detail'] if item else ZERO
        allocated=item['allocated'] if item else ZERO
        source_hierarchy=item.get('hierarchy') if item else None
        hierarchy_count=source_hierarchy.get('difference_count',0) if source_hierarchy else 0
        hierarchy_differences+=hierarchy_count
        allocated_complete=item is not None and value==detail and detail==allocated and not hierarchy_count
        reconciled=item is not None and value==detail and (detail==allocated or item['shared_scope'] or item['component_delta'] is not None)
        if value or item:
            allocation_complete &= allocated_complete
            reconciled_complete &= reconciled
        if item and item['shared_scope']:shared+=detail-allocated
        if item and item['component_delta'] is not None:
            component_differences+=item['component_delta'];component_absolute+=abs(item['component_delta'])
            component_campaigns+=item['component_delta']!=0
        unmatched+=value-detail
        campaigns.append(dict(campaign_id=identifier,control_expense_rub=str(value),
            detailed_expense_rub=str(detail),allocated_expense_rub=str(allocated),
            difference_rub=str(value-detail),unallocated_expense_rub=str(value-allocated),
            reported_aggregate_difference_rub=item.get('aggregate_delta') if item else None,aggregation_basis=item.get('aggregation_basis') if item else None,
            reported_component_difference_rub=str(item['component_delta']) if item and item['component_delta'] is not None else None,
            reconciled=reconciled,allocation_complete=allocated_complete,
            source_reconciliation=({**{k:v for k,v in source_hierarchy.items() if k!='nodes'},
                'differences':[n for n in source_hierarchy['nodes'] if n['difference_rub'] is not None and number(n['difference_rub'])!=0]} if source_hierarchy else None),
            statistics=item['statistics'] if item else None,scope=item['scope'] if item else 'unmapped'))
    total=sum(controls.values(),ZERO);allocated=sum(products.values(),ZERO)
    def rates(expense,base,prefix='drr_'):
        return {prefix+name:percent(expense,number(base[field]) if base.get(field) is not None else None)
                for name,field in [('in_orders','ordered_rub'),('in_gross_sales','sales_rub'),('in_net_sales','realized_rub')]}
    rows=[]
    for sku in sorted(products.keys()|bases.keys()):
        base=bases.get(sku,{})
        direct=products.get(sku,ZERO) if control_complete else products.get(sku)
        value=direct if allocation_complete else None
        metrics={}
        for scope,s in statistics.get(sku,{}).items():
            units=s.get('attributed_orders') if s.get('attributed_orders') is not None else s.get('attributed_units')
            metrics[scope]={**{k:str(s[k]) if s.get(k) is not None else None for k in ('expense_rub','views','clicks','carts','attributed_units','attributed_orders','attributed_revenue_rub')},
                'ctr_percent':percent(s.get('clicks'),s.get('views')),
                'cpc_rub':str(s['expense_rub']/s['clicks']) if s.get('clicks') else None,
                'cpo_rub':str(s['expense_rub']/units) if units else None,
                'drr_reported_attribution':percent(s['expense_rub'],s.get('attributed_revenue_rub'))}
        rows.append(dict(sku=sku,direct_expense_rub=str(direct) if direct is not None else None,
            expense_rub=str(value) if value is not None else None,metrics_by_scope=metrics,**rates(value,base),
            **rates(direct,base,'drr_direct_')))
    summary_base={}
    for field in ('ordered_rub','sales_rub','realized_rub'):
        summary_base[field]=str(sum((number(b[field]) for b in bases.values()),ZERO)) if bases_complete and all(b.get(field) is not None for b in bases.values()) else None
    return dict(products=rows,campaigns=campaigns,summary=dict(
        expense_rub=str(total) if control_complete else None,known_expense_rub=str(total),
        allocated_expense_rub=str(allocated),unallocated_expense_rub=str(total-allocated),
        confirmed_shared_expense_rub=str(shared),unmatched_expense_rub=str(unmatched),reported_component_difference_rub=str(component_differences),
        reported_component_difference_absolute_rub=str(component_absolute),campaigns_with_component_differences=component_campaigns,
        source_hierarchy_difference_count=hierarchy_differences,sku_detail_reconciliation_complete=bool(allocation_complete),
        control_reconciliation_complete=bool(reconciled_complete),
        allocation_complete=bool(allocation_complete),control_complete=bool(control_complete),
        **rates(total if control_complete else None,summary_base)),
        warning='Статистика рекламы отдельно от финансовых списаний. Общие расходы не распределены. '
                'drr_direct относится только к подтверждённым прямым расходам SKU и не заменяет полный ДРР. '
                'Расходы Комбо/CPO складываются только внутри отдельной сверяемой кампании. '
                'Атрибутированные продажи разных инструментов могут пересекаться.')


def align_daily_controls(fragments,control_days):
    """Align CPC at identical day/campaign grain. Preserve a differing aggregate as diagnostic."""
    controls={}
    for row in control_days:
        controls.setdefault(row['campaign_id'],{})[row['date']]=number(row['expense_rub'])
    result=[]
    for original in fragments:
        fragment=dict(original);reference=controls.get(fragment['campaign_id']);daily={}
        if fragment['scope']=='cpc' and reference is not None:
            for row in fragment.get('days',[]):daily[row['date']]=daily.get(row['date'],ZERO)+number(row['expense_rub'])
            if daily and all(daily.get(day,ZERO)==reference.get(day,ZERO) for day in daily.keys()|reference.keys()):
                total=sum(daily.values(),ZERO);allocated=sum((number(r['expense_rub']) for r in fragment['products']),ZERO)
                fragment.update(reported_aggregate_difference_rub=str(number(fragment['expense_rub'])-total),
                    report_declared_total_rub=fragment['expense_rub'],expense_rub=str(total),
                    component_difference_rub=str(total-allocated),aggregation_basis='independently_matched_day_campaign_statistics')
        result.append(fragment)
    return result
