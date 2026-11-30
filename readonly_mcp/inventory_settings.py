"""User-confirmed local planning assumptions, isolated from costs and taxes."""
from datetime import date,datetime,timezone
from typing import Annotated
from decimal import Decimal,InvalidOperation
from pydantic import BaseModel,ConfigDict,Field,field_validator
from readonly_mcp.ozon_identity import identifier

Day=Annotated[int,Field(strict=True,ge=0,le=365)]


class IncomingInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str=Field(min_length=1,max_length=200)
    units:Annotated[int,Field(strict=True,ge=1,le=10000000)]
    arrival_date:date


class PlanningInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    sku:str
    daily_demand:str|None=None
    lead_days:Day|None=None
    review_days:Annotated[int,Field(strict=True,ge=1,le=365)]|None=None
    safety_days:Day|None=None
    pack_size:Annotated[int,Field(strict=True,ge=1,le=100000)]|None=None
    incoming:list[IncomingInput]|None=Field(default=None,max_length=1000)
    incoming_complete:bool|None=Field(default=None,strict=True)

    @field_validator('sku')
    @classmethod
    def sku_value(cls,value):return identifier(value)

    @field_validator('daily_demand')
    @classmethod
    def demand_value(cls,value):
        if value is None:return None
        try:number=Decimal(value.replace(',','.'))
        except InvalidOperation:raise ValueError('Invalid daily demand') from None
        if not number.is_finite() or number<0:raise ValueError('Daily demand must be finite and nonnegative')
        return str(number)


def settings_context(market,cabinet):
    return dict(market=market,cabinet=cabinet,dataset='inventory_planning_v1',date_from='2000-01-01',date_to='2000-01-01',date_basis='user_planning_assumptions',currency='RUB')


def load_planning(store,market,cabinet):
    saved=store.latest_snapshot(settings_context(market,cabinet))
    return saved['payload']['settings'] if saved else {}


def save_planning(store,market,cabinet,entries):
    if not entries or len(entries)>1000:raise ValueError('Supply 1–1000 user-confirmed planning entries')
    if len({r.sku for r in entries})!=len(entries):raise ValueError('Duplicate planning SKU')
    settings=load_planning(store,market,cabinet)
    for row in entries:
        data=row.model_dump(mode='json',exclude_unset=True);sku=data.pop('sku')
        if not data:raise ValueError('No planning settings supplied')
        if 'incoming' in data and data['incoming'] is not None and len({r['id'] for r in data['incoming']})!=len(data['incoming']):raise ValueError('Duplicate shipment ID')
        # Replacing arrival dates or quantities requires renewed completeness confirmation.
        if 'incoming' in data and 'incoming_complete' not in data:data['incoming_complete']=False
        settings[sku]={**settings.get(sku,{}),**data}
    stamp=datetime.now(timezone.utc).isoformat()
    revision=store.save_snapshot(settings_context(market,cabinet),dict(settings=settings,recorded_at=stamp,source='user_chat'),complete=True)
    return dict(status='settings_saved',market=market,cabinet=cabinet,revision=revision,settings=settings)
