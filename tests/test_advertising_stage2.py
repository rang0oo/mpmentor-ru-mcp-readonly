from datetime import date
from uuid import UUID
import pytest
from readonly_mcp.ozon_advertising import parse_all_sku_orders,parse_all_sku_daily,get_ozon_advertising_details,parse_cpc_csv
D=date(2026,11,22)


def test_all_sku_orders_attribute_expense_to_promoted_sku_and_validate_period():
    csv='Дата;ID заказа;Номер заказа;SKU;SKU продвигаемого товара;Артикул;Количество;Стоимость продажи, ₽;Расход, ₽\n22.11.2026;1;a;10;20;x;2;200,00;12,00\n'
    result=parse_all_sku_orders(csv,D,D)
    assert result['products'][0]['sku']=='20'
    assert result['products'][0]['expense_rub']=='12.00'
    assert result['products'][0]['attributed_units']=='2'
    with pytest.raises(ValueError):parse_all_sku_orders(csv,D.replace(day=21),D.replace(day=21))
    with pytest.raises(ValueError):parse_all_sku_orders(csv+csv.splitlines()[1]+'\n',D,D)


def test_all_sku_daily_is_control_not_sku_allocation():
    csv='Дата;Продвижение;Расход, ₽;Продажи из поиска, ₽;Продажи из рекомендаций, ₽;Заказы из поиска;Заказы из рекомендаций\n22.11.2026;Включено;12,00;100,00;100,00;1;1\n'
    result=parse_all_sku_daily(csv,D,D)
    assert result['expense_rub']=='12.00'
    assert result['products']==[]


@pytest.mark.asyncio
async def test_all_sku_job_uses_namespaced_bounds_and_verifies_kind_and_window(monkeypatch):
    from readonly_mcp import ozon_advertising as module
    calls=[]
    async def request(operation,**kwargs):
        calls.append((operation,kwargs))
        if operation.endswith('orders_gene'):
            assert kwargs['query']=={'timeBounds.from':'2026-11-21T21:00:00Z','timeBounds.to':'2026-11-22T20:59:59Z'}
            return {'UUID':'11111111-1111-4111-8111-111111111111'}
        if operation.endswith('_uuid'):
            return {'state':'OK','kind':'ALL_SKU_PROMO_ORDERS','request':None,
              'timeBounds':{'from':'2026-11-21T21:00:00Z','to':'2026-11-22T20:59:59.999999999Z'}}
        return 'Дата;ID заказа;Номер заказа;SKU;SKU продвигаемого товара;Артикул;Количество;Стоимость продажи, ₽;Расход, ₽\n22.11.2026;1;a;10;20;x;2;200,00;12,00\n'
    monkeypatch.setattr(module,'request',request)
    result=await get_ozon_advertising_details('cpo_all_orders',D,D)
    assert result['expense_rub']=='12.00'
    assert len(calls)==3


def test_cpc_declared_total_mismatch_is_not_ignored():
    header='День;sku;Показы;Клики;Добавления в корзину;Расход, ₽, с НДС;Продано товаров;Продажи в продвижении, ₽\n'
    csv=header+'22.11.2026;10;100;10;3;10;2;100\nВсего;;100;10;3;20;2;100\n'
    result=parse_cpc_csv(csv,'1',D,D)
    assert result['expense_rub']=='20'
    assert result['products'][0]['expense_rub']=='10'
    assert result['component_difference_rub']=='10'
