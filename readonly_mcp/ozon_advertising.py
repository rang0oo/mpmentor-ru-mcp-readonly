"""Verified Ozon Performance CSV contracts; attribution is not realized revenue."""
from readonly_mcp import collection
import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from readonly_mcp.analytics import _number
from readonly_mcp.rnp_economics import percent
from readonly_mcp.marketplace_time import parse_timestamp


class ReportRateLimited(ValueError):
    """Explicit HTTP 429: the request was rejected, not an uncertain submission."""
    def __init__(self,retry_after=60):
        self.retry_after=max(1,int(retry_after or 60))
        super().__init__('Ozon Performance rejected request with HTTP 429')


def decimal_cell(value):
    return _number(value.replace('\u00a0','').replace(' ','').replace(',','.'),
                   'CSV amount',signed=True)


def csv_rows(text,first_column):
    lines=text.lstrip('\ufeff').splitlines()
    header=next((i for i,line in enumerate(lines) if line.startswith(first_column+';')),None)
    if header is None:
        raise ValueError('Unrecognized Ozon CSV header')
    return csv.DictReader(io.StringIO('\n'.join(lines[header:])),delimiter=';')


def parse_cpc_csv(text,campaign_id,start,end):
    products,days,seen={},[],set()
    declared_total=None
    columns={'views':'Показы','clicks':'Клики','carts':'Добавления в корзину',
        'expense_rub':'Расход, ₽, с НДС','attributed_units':'Продано товаров',
        'attributed_revenue_rub':'Продажи в продвижении, ₽'}
    for record in csv_rows(text,'День'):
        if record['День']=='Всего':
            if declared_total is not None:raise ValueError('Duplicate CPC total row')
            declared_total=decimal_cell(record['Расход, ₽, с НДС'])
            continue
        day=datetime.strptime(record['День'],'%d.%m.%Y').date()
        sku=record['sku']
        if not sku.isdigit() or not start<=day<=end or (day,sku) in seen:
            raise ValueError('Invalid or repeated CPC row')
        seen.add((day,sku))
        values={key:decimal_cell(record[column]) for key,column in columns.items()}
        if any(values[key]<0 or values[key]!=int(values[key]) for key in ('views','clicks','carts','attributed_units')):
            raise ValueError('Invalid CPC counter')
        days.append(dict(date=str(day),sku=sku,**{k:str(v) for k,v in values.items()}))
        item=products.setdefault(sku,{key:Decimal(0) for key in columns})
        for key,value in values.items():item[key]+=value
    rows=[]
    for sku,item in products.items():
        rows.append(dict(sku=sku,**{key:str(value) for key,value in item.items()},
            ctr_percent=percent(item['clicks'],item['views']),
            cpc_rub=float(item['expense_rub']/item['clicks']) if item['clicks'] else None,
            cpo_rub=float(item['expense_rub']/item['attributed_units']) if item['attributed_units'] else None,
            drr_attributed_percent=percent(item['expense_rub'],item['attributed_revenue_rub'])))
    total=sum((p['expense_rub'] for p in products.values()),Decimal(0))
    component_difference=declared_total-total if declared_total is not None else None
    return dict(status='ok',campaign_id=campaign_id,products=rows,days=days,
        scope='one_CPC_campaign',expense_rub=str(declared_total if declared_total is not None else total),
        component_difference_rub=str(component_difference) if component_difference is not None else None,
        declared_total=str(declared_total) if declared_total is not None else None,
        warning='Атрибутированные рекламные продажи — не фактические выкупы и не вся выручка SKU.')


def parse_cpo_csv(text):
    rows,seen=[],set()
    for record in csv_rows(text,'SKU'):
        sku=record['SKU']
        if not sku.isdigit() or sku in seen:
            raise ValueError('Invalid or duplicate CPO SKU')
        seen.add(sku)
        rows.append(dict(sku=sku,article=record['Артикул'],
            combo_expense_rub=str(decimal_cell(record['Расход ("Комбо-модель"), ₽'])),
            cpo_expense_rub=str(decimal_cell(record['Расход ("Оплата за заказ"), ₽']))))
    return dict(status='ok',scope='selected_products_only',products=rows,
                warning='Включает только отчёт выбранных товаров, не инструмент «все товары». '
                        'Комбо-модель и CPO сохранены отдельно; пересечение с CPC не сверено.')


def parse_all_sku_daily(text,start,end):
    days=[];seen=set()
    for row in csv_rows(text,'Дата'):
        day=datetime.strptime(row['Дата'],'%d.%m.%Y').date()
        if not start<=day<=end or day in seen:raise ValueError('Invalid all-SKU day')
        seen.add(day)
        days.append(dict(date=str(day),expense_rub=str(decimal_cell(row['Расход, ₽']))))
    return dict(status='ok',scope='all_sku_daily_control',products=[],days=days,
        expense_rub=str(sum((Decimal(r['expense_rub']) for r in days),Decimal(0))),
        warning='Дневной контроль без SKU. Не распределять по товарам пропорционально продажам.')


def parse_all_sku_orders(text,start,end):
    products={};seen=set();days=[]
    for row in csv_rows(text,'Дата'):
        day=datetime.strptime(row['Дата'],'%d.%m.%Y').date()
        sku=row['SKU продвигаемого товара'];sold=row['SKU']
        key=(row['ID заказа'],sold,sku,str(day))
        if not start<=day<=end or not sku.isdigit() or not sold.isdigit() or not row['ID заказа'] or key in seen:
            raise ValueError('Invalid or duplicate all-SKU order line')
        seen.add(key)
        q=decimal_cell(row['Количество'])
        if q<0 or q!=q.to_integral_value():raise ValueError('Invalid all-SKU quantity')
        expense=decimal_cell(row['Расход, ₽']);revenue=decimal_cell(row['Стоимость продажи, ₽'])
        item=products.setdefault(sku,dict(expense_rub=Decimal(0),attributed_units=Decimal(0),attributed_revenue_rub=Decimal(0)))
        for k,v in dict(expense_rub=expense,attributed_units=q,attributed_revenue_rub=revenue).items():item[k]+=v
        days.append(dict(date=str(day),sku=sku,sold_sku=sold,expense_rub=str(expense)))
    return dict(status='ok',scope='all_sku_orders',
        products=[dict(sku=sku,**{k:str(v) for k,v in item.items()}) for sku,item in products.items()],days=days,
        expense_rub=str(sum((r['expense_rub'] for r in products.values()),Decimal(0))),
        warning='Расход относится к SKU продвигаемого товара. Продажи атрибутированные, не фактические выкупы.')


async def request(operation,*,query=None,body=None,path_values=None):
    from ozon_perf_mcp import server
    spec=server.catalog.get(operation)
    if spec is None or spec.safety!='read':
        raise ValueError('Only catalogued read operations are permitted')
    async def fetch():
        response=await server.client.call_spec(spec,query=query,json_body=body,path_values=path_values)
        if not response.get('ok'):
            if response.get('code')==429 or response.get('status')==429:
                raise ReportRateLimited(response.get('retry_after_seconds'))
            raise ValueError('Ozon Performance report request failed: '+str(response.get('error_type','unavailable')))
        return response['data']
    return await collection.read(['ozonperf',operation,query,body,path_values],fetch,cache=False)


async def get_ozon_advertising_details(report_kind:Literal['cpc','cpo_selected','cpo_all','cpo_all_orders'],
    date_from:date,date_to:date,campaign_id:str|None=None,report_id:UUID|None=None)->dict:
    """Детальная реклама Ozon напрямую: CPC по дням/SKU либо CPO выбранных товаров.

    CPC требует один campaign_id из Ozon Performance. CPO — весь инструмент
    выбранных товаров, не отдельная кампания и не «все товары». Не складывай
    CPC/Комбо-модель/CPO без сверки пересечений. Выручка — атрибутированная.
    Создаёт только отчёт, не меняет рекламу. При in_progress повтори с теми же
    параметрами и report_id после retry_after; не создавай новый отчёт.
    cpo_all — дневной контроль «все товары» без SKU; cpo_all_orders — расход
    по продвигаемым SKU из отчёта заказов. Эти два отчёта не складываются.
    Не является полным рекламным итогом кабинета, медиа не покрыта.
    """
    msk=timezone(timedelta(hours=3))
    if date_from>date_to or (date_to-date_from).days>=31 or date_to>=datetime.now(msk).date():
        raise ValueError('Use 1..31 completed days')
    if report_kind=='cpc' and (not campaign_id or not campaign_id.isdigit()):
        raise ValueError('CPC requires a numeric campaign_id')
    if report_kind not in ('cpc','cpo_selected','cpo_all','cpo_all_orders'):
        raise ValueError('Unknown report kind')
    if report_kind!='cpc' and campaign_id:
        raise ValueError('CPO report covers selected-products instrument; omit campaign_id')
    start=datetime.combine(date_from,datetime.min.time(),msk).astimezone(timezone.utc)
    stop=(datetime.combine(date_to+timedelta(days=1),datetime.min.time(),msk)-timedelta(seconds=1)).astimezone(timezone.utc)
    if report_id is None:
        report_id=UUID(await submit_report(report_kind,date_from,date_to,campaign_id))
    state=await request('ozonperf_get_api_client_statistics_uuid',path_values={'UUID':str(report_id)})
    if state['state'] in ('NOT_STARTED','IN_PROGRESS'):
        return dict(status='in_progress',report_id=str(report_id),retry_after=10)
    if state['state']!='OK':
        return dict(status='unavailable',report_id=str(report_id),message='Ozon не сформировал отчёт')
    original=(state.get('timeBounds') if report_kind in ('cpo_all','cpo_all_orders') else state.get('request'))
    if not original:raise ValueError('Report has no verifiable date bounds')
    # Ozon returns nanoseconds; Python 3.10 accepts microseconds only.
    received_stop=parse_timestamp(original['to'])
    if (parse_timestamp(original['from'])!=start or
        not stop<=received_stop<stop+timedelta(seconds=1)):
        raise ValueError('Report dates do not match requested dates')
    if report_kind=='cpc' and original['campaigns']!=[campaign_id]:
        raise ValueError('Report campaign mismatch')
    expected_kind={'cpc':'STATS','cpo_selected':'SEARCH_PROMO_ORGANISATION_PRODUCTS',
                   'cpo_all':'ALL_SKU_PROMO_PRODUCTS','cpo_all_orders':'ALL_SKU_PROMO_ORDERS'}[report_kind]
    if state['kind']!=expected_kind:
        raise ValueError('Report type mismatch')
    text=await request('ozonperf_get_api_client_statistics_report',query={'UUID':str(report_id)})
    if not isinstance(text,str):
        raise ValueError('Expected a single CSV report')
    if report_kind=='cpc':result=parse_cpc_csv(text,campaign_id,date_from,date_to)
    elif report_kind=='cpo_selected':result=parse_cpo_csv(text)
    elif report_kind=='cpo_all':result=parse_all_sku_daily(text,date_from,date_to)
    else:result=parse_all_sku_orders(text,date_from,date_to)
    return {**result,'report_id':str(report_id),'date_from':str(date_from),'date_to':str(date_to),
            'currency':'RUB','date_basis':'Ozon Performance statistics date',
            'retrieved_at':datetime.now(timezone.utc).isoformat()}


async def submit_report(report_kind,date_from,date_to,campaign_id=None):
    msk=timezone(timedelta(hours=3))
    start=datetime.combine(date_from,datetime.min.time(),msk).astimezone(timezone.utc)
    stop=(datetime.combine(date_to+timedelta(days=1),datetime.min.time(),msk)-timedelta(seconds=1)).astimezone(timezone.utc)
    if report_kind=='cpc':
        job=await request('ozonperf_post_api_client_statistics',body=dict(
        campaigns=[campaign_id],dateFrom=str(date_from),dateTo=str(date_to),groupBy='DATE'))
    elif report_kind=='cpo_selected':
        job=await request('ozonperf_post_api_client_statistic_products_generate',body={
        'from':start.isoformat().replace('+00:00','Z'),'to':stop.isoformat().replace('+00:00','Z')})
    else:
        operation=('ozonperf_get_api_client_statistics_all_sku_promo_products_ge' if report_kind=='cpo_all'
               else 'ozonperf_get_api_client_statistics_all_sku_promo_orders_gene')
        job=await request(operation,query={'timeBounds.from':start.isoformat().replace('+00:00','Z'),
                         'timeBounds.to':stop.isoformat().replace('+00:00','Z')})
    return str(UUID(job['UUID']))
