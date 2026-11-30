"""Reviewed, versioned, atomic local imports; no marketplace writes or API calls."""
import hashlib
import json
from contextlib import contextmanager
from datetime import date,datetime,timezone
from decimal import Decimal
from typing import Literal,Any
from readonly_mcp.business_store import BusinessStore,encoded,decimal_input
from readonly_mcp.business_settings import active_cabinet,CostInput,TaxInput
from readonly_mcp.inventory_settings import PlanningInput,settings_context,save_planning
from readonly_mcp.profit_inputs import ExpenseInput,TaxAmount,ReturnRecovery,profit_context
from readonly_mcp.expense_ledger import number
from readonly_mcp.ozon_identity import identifier
from readonly_mcp.business_import_files import read_rows
from readonly_mcp.valuation_inputs import BalanceEntry,ValuationBook,book_context

MODELS=dict(costs=CostInput,tax=TaxInput,planning=PlanningInput,expenses=ExpenseInput,taxes=TaxAmount,returns=ReturnRecovery,balance=BalanceEntry)


def context(market,cabinet,dataset):
    return dict(market=market,cabinet=cabinet,dataset=dataset,date_from='2000-01-01',date_to='2000-01-01',date_basis='reviewed_user_import',currency='RUB')


def digest(value):return hashlib.sha256(encoded(value).encode()).hexdigest()


def target_context(market,cabinet,kind,start,end):
    if kind=='planning':return settings_context(market,cabinet)
    if kind=='balance':
        if start is None or str(start)!=str(end):raise ValueError('Balance import requires one exact date_from=date_to')
        return book_context(market,cabinet,start)
    if kind in ('expenses','taxes','returns'):
        if start is None or end is None:raise ValueError('Specify the exact recognition period')
        return profit_context(market,cabinet,date.fromisoformat(str(start)),date.fromisoformat(str(end)),'profit_inputs_v1')
    return None


def base_state(store,market,cabinet,kind,start,end):
    ctx=target_context(market,cabinet,kind,start,end)
    if ctx:
        saved=store.latest_snapshot(ctx)
        state=dict(snapshot_id=saved['id'] if saved else None,payload=saved['payload'] if saved else {})
        if kind=='returns':
            reference=store.latest_snapshot({**ctx,'dataset':'business_profit_v1'})
            state['return_source_snapshot_id']=reference['id'] if reference else None
            state['return_line_ids']=sorted(r['line_id'] for r in reference['payload'].get('trade_lines',[]) if r['kind']=='return') if reference else []
        return state
    return store.settings_history(market,cabinet)


def normalize(kind,rows,start,end):
    valid=[];errors=[];seen=set()
    for index,original in enumerate(rows,2):
        try:
            if not isinstance(original,dict):raise ValueError('Row must be an object')
            row={k:v for k,v in original.items() if v is not None and v!=''}
            for key in ('sku','article','id','line_id'):
                if key in row and (not isinstance(row[key],str) or not row[key].strip() or row[key]!=row[key].strip()):
                    raise ValueError('Identifiers must be exact nonempty text without edge spaces')
            if 'sku' in row:identifier(row['sku'])
            if kind=='balance':
                if isinstance(row.get('units'),str):row['units']=int(row['units'])
                if isinstance(row.get('owned'),str):
                    if row['owned'] not in ('true','false'):raise ValueError('Use true or false for ownership')
                    row['owned']=row['owned']=='true'
            if kind=='planning':
                for key in ('lead_days','review_days','safety_days','pack_size'):
                    if key in row and isinstance(row[key],str):row[key]=int(row[key])
                if isinstance(row.get('incoming'),str):row['incoming']=json.loads(row['incoming'])
                if isinstance(row.get('incoming_complete'),str):
                    if row['incoming_complete'] not in ('true','false'):raise ValueError('Use true or false')
                    row['incoming_complete']=row['incoming_complete']=='true'
            model=MODELS[kind].model_validate(row)
            row=model.model_dump(mode='json',exclude_unset=True,exclude_none=True)
            if kind=='costs':
                if not row.get('sku'):raise ValueError('Import requires exact SKU; article-only costs can be entered through save_business_settings')
                row['amount']=decimal_input(row['amount']);key=(row['sku'],row['effective_from'])
            elif kind=='tax':
                for field in ('rate_percent','vat_percent'):
                    if field in row:row[field]=decimal_input(row[field],percentage=True)
                key=row['effective_from']
            elif kind=='planning':
                if len(row)==1:raise ValueError('No planning values')
                incoming=row.get('incoming',[])
                if len({r['id'] for r in incoming})!=len(incoming):raise ValueError('Duplicate incoming ID')
                key=row['sku']
            else:
                row['amount']=decimal_input(row['amount']) if kind=='returns' else str(number(row['amount'].replace(',','.')))
                if row.get('date') and not str(start)<=row['date']<=str(end):raise ValueError('Recognition date outside period')
                key=row['line_id'] if kind=='returns' else row['id']
            if key in seen:raise ValueError('Duplicate identity in batch')
            seen.add(key);valid.append(row)
        except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
            errors.append(dict(row=index,error=str(exc)))
    return valid,errors


def comparable(value,key=None):
    if isinstance(value,dict):return {k:comparable(v,k) for k,v in value.items()}
    if isinstance(value,list):return [comparable(v) for v in value]
    if value is not None and key in ('amount','rate_percent','vat_percent','daily_demand','unit_value'):
        return Decimal(str(value)).normalize()
    return value


def changes_for(kind,rows,base):
    changes=[]
    for row in rows:
        previous=None
        if kind in ('costs','tax'):
            for revision in base['revisions']:
                value=json.loads(revision['payload'])
                if revision['kind']!=('cost' if kind=='costs' else 'tax'):continue
                if value['effective_from']!=row['effective_from']:continue
                if kind=='costs' and value.get('sku')!=row.get('sku'):continue
                previous={k:v for k,v in value.items() if k in MODELS[kind].model_fields and v is not None}
        elif kind=='planning':previous=base['payload'].get('settings',{}).get(row['sku'])
        elif kind=='balance':
            previous=next((r for r in base['payload'].get('book',{}).get('entries',[]) if r['id']==row['id']),None)
            if previous:previous={k:v for k,v in previous.items() if v is not None}
        else:
            key='line_id' if kind=='returns' else 'id'
            previous=next((r for r in base['payload'].get(kind,[]) if r[key]==row[key]),None)
            if previous:previous={k:v for k,v in previous.items() if v is not None}
        after=row
        if kind=='planning':
            after={**(previous or {}),**{k:v for k,v in row.items() if k!='sku'}}
            if 'incoming' in row and 'incoming_complete' not in row:after['incoming_complete']=False
        changes.append(dict(operation='unchanged' if comparable(previous)==comparable(after) else 'update' if previous is not None else 'add',before=previous,after=after))
    return changes


class TransactionStore(BusinessStore):
    """Reuse existing validation/writers inside one SQLite transaction."""
    def __init__(self,path,db):self.path=path;self.db=db
    @contextmanager
    def connection(self):yield self.db


def merged_balance(base,rows):
    book=base.get('book',{})
    entries={r['id']:r for r in book.get('entries',[])}
    entries.update({r['id']:r for r in rows})
    return ValuationBook.model_validate(dict(entries=list(entries.values()),scenarios=book.get('scenarios',[]),complete_categories=[],no_overlap_confirmed=False))


def apply(store,market,cabinet,preview):
    kind=preview['kind'];rows=[r for r,c in zip(preview['rows'],preview['changes']) if c['operation']!='unchanged']
    if not rows:return dict(revisions=0,unchanged=True)
    if kind in ('costs','tax'):
        for row in rows:
            store.save_settings(market,cabinet,**({'costs':[row]} if kind=='costs' else {'tax':row}))
        return dict(revisions=len(rows))
    if kind=='balance':
        book=merged_balance(preview['base']['payload'],rows)
        ctx=target_context(market,cabinet,kind,preview['date_from'],preview['date_to'])
        payload=dict(book=book.model_dump(mode='json'),source='user_chat',entry_method='reviewed_import',import_preview_id=preview['preview_id'],recorded_at=datetime.now(timezone.utc).isoformat())
        return dict(snapshot_id=store.save_snapshot(ctx,payload,complete=True))
    if kind=='planning':
        written=save_planning(store,market,cabinet,[PlanningInput.model_validate(r) for r in rows])
        return dict(snapshot_id=written['revision'],updated_skus=len(rows))
    ctx=target_context(market,cabinet,kind,preview.get('date_from'),preview.get('date_to'))
    values=dict(preview['base']['payload'])
    for name in ('expenses','taxes','returns'):values.setdefault(name,[])
    for name in ('expenses_complete','taxes_complete'):values.setdefault(name,False)
    key='line_id' if kind=='returns' else 'id';indexed={r[key]:r for r in values[kind]}
    indexed.update({r[key]:r for r in rows});values[kind]=list(indexed.values())
    if kind in ('expenses','taxes'):values[kind+'_complete']=False
    values['source']='user_chat'
    values['entry_method']='reviewed_import'
    values['import_preview_id']=preview['preview_id']
    return dict(snapshot_id=store.save_snapshot(ctx,values,complete=True))


def business_import(action:Literal['template','preview','review','commit','history'],market:Literal['wb','ozon'],
                    kind:Literal['costs','tax','planning','expenses','taxes','returns','balance']|None=None,
                    rows:list[dict]|None=None,path:str|None=None,sheet:str|None=None,
                    date_from:date|None=None,date_to:date|None=None,preview_id:int|None=None,
                    confirmed:bool=False,offset:int=0,limit:int=50)->dict[str,Any]:
    """Локальный ввод и импорт CSV/XLSX с предпросмотром, версиями и защитой от дублей.

    template возвращает точные столбцы. preview принимает либо rows из чата, либо
    явно указанный пользователем path. UTF-8 CSV; XLSX — значения без формул,
    даты ISO-текстом, SKU/артикулы текстом. До 1000 строк, 5 МБ. Не угадывай значения.
    preview сохраняет черновик, но не применяет бизнес-настройки. review показывает
    страницы черновика. Покажи изменения пользователю до commit. confirmed=true
    передавай только после явного согласия на показанный preview_id; общий запрос
    отчёта не разрешает менять настройки. Commit связан с площадкой и активным
    кабинетом; изменение исходной базы требует нового preview. Повтор commit не
    создаёт дублей. Ошибка откатывает весь пакет. Никаких запросов/записей WB/Ozon.
    Себестоимость — точный SKU, RUB за единицу, effective_from. Налоговый режим
    выбирает пользователь, автоматических ставок нет. planning сохраняет только
    указанные поля, incoming — JSON-массив, пустой список и полнота требуют явного
    подтверждения. lead_days включает производство и поставку. expenses/taxes/
    returns требуют точного периода (до 31 дня), обновляют только указанные ID,
    сохраняя остальные строки и списки; изменённая полнота расходов/налогов снимается.
    balance: реестр активов/обязательств с date_from=date_to и date в каждой строке;
    уникальный evidence_id, доля только этого кабинета, собственность/состояние запасов
    заданы явно. Изменение реестра снимает полноту и отсутствие пересечений; их
    подтверждают затем через business_valuation по всем текущим данным.
    Не импортируй расходы маркетплейса повторно как внешние. После commit явно
    пересобери соответствующие business_profit/rnp/inventory и business_dashboard
    через calculate/assemble. Сохранённые отчёты сами не переписываются.
    """
    if action not in ('template','preview','review','commit','history') or market not in ('wb','ozon'):raise ValueError('Invalid action or market')
    if not 0<=offset or not 1<=limit<=100:raise ValueError('Invalid pagination')
    if action!='preview' and (rows is not None or path is not None or sheet is not None):raise ValueError('Input rows/path are accepted only by preview')
    if action=='template':
        if kind not in MODELS:raise ValueError('Specify kind')
        schema=MODELS[kind].model_json_schema()
        if kind=='costs':schema['required']=list(dict.fromkeys(schema.get('required',[])+['sku']))
        return dict(kind=kind,columns=list(MODELS[kind].model_fields),required_columns=schema.get('required',[]),schema=schema,date_format='YYYY-MM-DD text',currency='RUB',identifier_format='text',max_rows=1000,max_bytes=5_000_000)
    cabinet=active_cabinet(market);store=BusinessStore();ctx=context(market,cabinet,'business_import_preview_v1')
    if action=='preview':
        if kind not in MODELS or (rows is None)==(path is None):raise ValueError('Specify kind and exactly one of rows/path')
        target_context(market,cabinet,kind,date_from,date_to)
        data=read_rows(path,sheet) if path else rows
        if not data or len(data)>1000:raise ValueError('Use 1..1000 rows')
        normalized,errors=normalize(kind,data,date_from,date_to)
        if errors:return dict(status='invalid',errors=errors[:100],error_count=len(errors),business_data_changed=False)
        base=base_state(store,market,cabinet,kind,date_from,date_to)
        if kind=='returns':
            errors=[dict(row=i,error='Return line_id absent from the exact saved business_profit period; calculate it first') for i,r in enumerate(normalized,2) if r['line_id'] not in base['return_line_ids']]
            if errors:return dict(status='invalid',errors=errors[:100],error_count=len(errors),business_data_changed=False)
        if kind=='balance':
            try:merged_balance(base['payload'],normalized)
            except ValueError as exc:return dict(status='invalid',errors=[dict(error=str(exc))],error_count=1,business_data_changed=False)
        changes=changes_for(kind,normalized,base)
        preview=dict(kind=kind,rows=normalized,changes=changes,base=base,base_digest=digest(base),
            date_from=str(date_from) if date_from else None,date_to=str(date_to) if date_to else None,
            rows_digest=digest(normalized),created_at=datetime.now(timezone.utc).isoformat(),source_format=path.rsplit('.',1)[-1].lower() if path else 'chat')
        token=store.save_snapshot(ctx,preview,complete=True)
        return dict(status='ready_for_review',preview_id=token,market=market,cabinet=cabinet,kind=kind,count=len(normalized),
            rows=normalized[offset:offset+limit],changes=changes[offset:offset+limit],change_counts={op:sum(c['operation']==op for c in changes) for op in ('add','update','unchanged')},offset=offset,
            warnings=['Только локальная запись после подтверждения. Точные значения не сопоставляются по похожим артикулам.',
                'Записи с одинаковым ID обновляются; остальные сохраняются. Дата стоимости/налогового режима задаёт начало действия.',
                'Изменённый список внешних расходов/налогов теряет подтверждение полноты. Внешние расходы не должны дублировать удержания маркетплейса.'],business_data_changed=False)
    if action=='history':
        audit_ctx=context(market,cabinet,'business_import_audit_v1')
        with store.connection() as db:
            records=db.execute('SELECT id,payload,retrieved_at FROM snapshots WHERE context=? ORDER BY id DESC LIMIT ? OFFSET ?',
                (encoded(audit_ctx),limit,offset)).fetchall()
        return dict(market=market,cabinet=cabinet,offset=offset,revisions=[dict(snapshot_id=r['id'],**json.loads(r['payload'])) for r in records])
    if preview_id is None:raise ValueError('Specify preview_id')
    saved=store.snapshot_by_id(preview_id,ctx)
    if not saved:raise ValueError('Preview unavailable in active marketplace/cabinet')
    preview=saved['payload']
    if action=='review':return dict(preview_id=preview_id,kind=preview['kind'],count=len(preview['rows']),offset=offset,rows=preview['rows'][offset:offset+limit],changes=preview['changes'][offset:offset+limit])
    if not confirmed:raise ValueError('commit requires confirmed=true after reviewing preview_id')
    with store.connection() as db:
        db.execute('BEGIN IMMEDIATE');tx=TransactionStore(store.path,db)
        committed_ctx=context(market,cabinet,f'business_import_commit_{preview_id}')
        done=tx.latest_snapshot(committed_ctx)
        if done:return done['payload']
        if active_cabinet(market)!=cabinet:raise ValueError('Active cabinet changed')
        base=base_state(tx,market,cabinet,preview['kind'],preview.get('date_from'),preview.get('date_to'))
        if digest(base)!=preview['base_digest']:raise ValueError('Inputs changed after preview; create a new preview')
        result=apply(tx,market,cabinet,{**preview,'preview_id':preview_id})
        if active_cabinet(market)!=cabinet:raise ValueError('Active cabinet changed')
        stamp=datetime.now(timezone.utc).isoformat()
        audit=dict(preview_id=preview_id,kind=preview['kind'],count=len(preview['rows']),committed_at=stamp,result=result)
        audit_id=tx.save_snapshot(context(market,cabinet,'business_import_audit_v1'),audit,complete=True)
        response=dict(status='committed',market=market,cabinet=cabinet,audit_snapshot_id=audit_id,**audit)
        tx.save_snapshot(committed_ctx,response,complete=True)
        return response
