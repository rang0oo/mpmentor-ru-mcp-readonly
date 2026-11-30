"""Explicit local balance and scenario assumptions, isolated by cabinet and date."""
from datetime import date,datetime,timezone,timedelta
from typing import Literal,Annotated
from decimal import Decimal
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from readonly_mcp.business_store import decimal_input
from readonly_mcp.ozon_identity import identifier

Category=Literal['cash','receivables','inventory','other_assets','liabilities']
CATEGORIES=('cash','receivables','inventory','other_assets','liabilities')
Text=Annotated[str,Field(min_length=1,max_length=1000)]


class BalanceEntry(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:Text
    date:date
    category:Category
    amount:str
    evidence_id:Text=Field(description='Unique economic balance/document identity; do not duplicate one balance as cash and receivable')
    description:Text
    allocation_note:Text=Field(description='How this amount is exclusively assigned to this cabinet; shared balances must be explicitly divided')
    sku:str|None=None
    condition:Literal['standard','discounted','damaged']|None=None
    owned:bool|None=Field(default=None,strict=True)
    units:Annotated[int,Field(strict=True,ge=0,le=100000000)]|None=None
    unit_value:str|None=None

    @field_validator('id','evidence_id','description','allocation_note')
    @classmethod
    def meaningful_text(cls,value,info):
        if not value.strip() or (info.field_name in ('id','evidence_id') and value!=value.strip()):raise ValueError('Use nonempty text and exact IDs without edge spaces')
        return value

    @field_validator('amount','unit_value')
    @classmethod
    def money(cls,value):return decimal_input(value) if value is not None else None
    @field_validator('sku')
    @classmethod
    def sku_value(cls,value):return identifier(value) if value is not None else None
    @model_validator(mode='after')
    def inventory(self):
        if self.category=='inventory':
            if self.owned is not True or self.sku is None or self.condition is None or self.units is None or self.unit_value is None:
                raise ValueError('Inventory requires exact SKU, condition, owned=true, units and explicit unit_value')
            if Decimal(self.amount)!=self.units*Decimal(self.unit_value):raise ValueError('Inventory amount differs from units × unit_value')
        elif any(v is not None for v in (self.sku,self.condition,self.owned,self.units,self.unit_value)):
            raise ValueError('Stock fields belong only to inventory')
        return self


class ProfitScenario(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:Text
    profit_snapshot_ids:list[Annotated[int,Field(strict=True,ge=1)]]=Field(min_length=1,max_length=100)
    multiple_low:str
    multiple_base:str
    multiple_high:str
    justification:Text
    annualization_accepted:Literal[True]

    @field_validator('multiple_low','multiple_base','multiple_high')
    @classmethod
    def multiple(cls,value):return decimal_input(value)
    @model_validator(mode='after')
    def ordered(self):
        if not 0<Decimal(self.multiple_low)<=Decimal(self.multiple_base)<=Decimal(self.multiple_high)<=100:raise ValueError('Use explicit ordered positive multiples <=100')
        if len(set(self.profit_snapshot_ids))!=len(self.profit_snapshot_ids):raise ValueError('Duplicate profit snapshots')
        return self


class ValuationBook(BaseModel):
    model_config=ConfigDict(extra='forbid')
    entries:list[BalanceEntry]=Field(default_factory=list,max_length=1000)
    complete_categories:list[Category]=Field(default_factory=list)
    no_overlap_confirmed:bool=Field(default=False,strict=True)
    scenarios:list[ProfitScenario]=Field(default_factory=list,max_length=20)

    @model_validator(mode='after')
    def unique(self):
        for field in ('id','evidence_id'):
            if len({getattr(e,field) for e in self.entries})!=len(self.entries):raise ValueError('Duplicate balance or economic evidence ID')
        if len({s.id for s in self.scenarios})!=len(self.scenarios):raise ValueError('Duplicate scenario ID')
        if len(set(self.complete_categories))!=len(self.complete_categories):raise ValueError('Duplicate completeness category')
        return self


def book_context(market,cabinet,as_of):
    day=str(date.fromisoformat(str(as_of)))
    if date.fromisoformat(day)>datetime.now(timezone(timedelta(hours=3))).date():raise ValueError('Future balances are not confirmed assets')
    return dict(market=market,cabinet=cabinet,dataset='valuation_inputs_v1',date_from=day,date_to=day,date_basis='balance_at',currency='RUB')
