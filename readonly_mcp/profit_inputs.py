"""User-confirmed period inputs for management profit, stored locally only."""
from datetime import date
from datetime import date as CalendarDate
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.business_store import BusinessStore,decimal_input
from readonly_mcp.expense_ledger import number


class ExpenseInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(min_length=1)
    date:date
    amount:str=Field(description='RUB: positive expense, negative credit. Only costs absent from marketplace ledger.')
    description:str=Field(min_length=1)
    sku:str|None=None
    expense_type:Literal['operating','financial','other']|None=Field(default=None,description='User-confirmed expense classification; never assumed')


class ReturnRecovery(BaseModel):
    model_config=ConfigDict(extra='forbid')
    line_id:str=Field(min_length=1,description='Exact return line_id from business_profit questions')
    amount:str=Field(description='Actual recovered COGS for this whole line; explicit zero for unrecoverable goods')


class TaxAmount(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(min_length=1)
    kind:Literal['income','vat','other']
    amount:str=Field(description='Confirmed tax expense allocated to this cabinet and exact period, RUB; not a bank advance payment')
    sku:str|None=None
    date:CalendarDate|None=Field(default=None,description='Optional confirmed recognition day; absent means period-only, never spread automatically')


def profit_context(market,cabinet,start,end,dataset):
    if market not in ('wb','ozon') or start>end or (end-start).days>=31:
        raise ValueError('Use an ordered period of 1..31 days')
    return dict(market=market,cabinet=cabinet,dataset=dataset,date_from=str(start),date_to=str(end),
        date_basis='rrDate' if market=='wb' else 'accrual_date',currency='RUB')


def save_profit_inputs(market:Literal['wb','ozon'],date_from:date,date_to:date,
                       expenses:list[ExpenseInput]|None=None,returns:list[ReturnRecovery]|None=None,
                       taxes:list[TaxAmount]|None=None,expenses_complete:bool=False,
                       taxes_complete:bool=False)->dict:
    """Сохранить сообщённые пользователем расходы, восстановленную себестоимость и налоги периода.

    Только локальная БД активного кабинета. Не записывает ничего на WB/Ozon.
    Это полная новая редакция списков периода, не добавление: повтор не дублирует расходы.
    Не передавай рекламу/комиссии, уже входящие в business_expenses. SKU только точный.
    returns: фактическая восстановленная себестоимость строки возврата, не автоматически
    количество × текущая цена. Ноль только по явному ответу. Налоги — начисленный расход,
    не сумма переведённого аванса. taxes_complete=true подтверждает все налоги, включая НДС.
    Флаги полноты ставь только по явному подтверждению пользователя, включая отсутствие расходов.
    Режим и ставки сохраняются отдельно через save_business_settings и выбираются пользователем.
    """
    context=profit_context(market,active_cabinet(market),date_from,date_to,'profit_inputs_v1')
    values=dict(expenses=[x.model_dump(mode='json') for x in expenses or []],
        returns=[x.model_dump(mode='json') for x in returns or []],
        taxes=[x.model_dump(mode='json') for x in taxes or []],
        expenses_complete=expenses_complete,
        taxes_complete=taxes_complete,source='user_chat')
    for kind,key in (('expenses','id'),('returns','line_id'),('taxes','id')):
        ids=[r[key] for r in values[kind]]
        if len(set(ids))!=len(ids):raise ValueError('Duplicate input identity')
        for row in values[kind]:
            row['amount']=decimal_input(row['amount']) if kind=='returns' else str(number(row['amount']))
            if kind in ('expenses','taxes') and row.get('date') and not str(date_from)<=row['date']<=str(date_to):
                raise ValueError('Expense date outside requested period')
            if row.get('sku') is not None and (not row['sku'].strip() or row['sku']=='0'):
                raise ValueError('Use an explicit nonzero SKU or null for shared costs')
    identifier=BusinessStore().save_snapshot(context,values,complete=True)
    return dict(status='saved',context=context,snapshot_id=identifier,inputs=values)
