import pytest
from readonly_mcp.wb_order_prices import price_days


def test_spp_is_native_order_mean_and_partial_coverage_is_explicit():
    rows=[dict(srid='a',nmId=10,date='2026-11-16T10:00:00',priceWithDisc=200,finishedPrice=160,spp=20)]
    result=price_days(rows,'2026-11-16','2026-11-16')
    assert result[0]['spp_percent']=='20'
    assert result[0]['order_price_before_spp']=='200'
    assert result[0]['order_customer_price']=='160'
    assert result[0]['price_sample_units']==1
    with pytest.raises(ValueError):price_days(rows+rows,'2026-11-16','2026-11-16')


def test_zero_unsettled_price_is_unknown_not_free_product():
    result=price_days([dict(srid='a',nmId=10,date='2026-11-16',priceWithDisc=0,finishedPrice=0,spp=0)],'2026-11-16','2026-11-16')
    assert result[0]['spp_percent'] is None


def test_later_order_revision_replaces_same_identity_without_double_count(monkeypatch):
    import asyncio
    from wb_mcp import server
    from readonly_mcp.wb_order_prices import collect_order_prices
    from datetime import date
    first=dict(srid='a',nmId=10,date='2026-11-16',lastChangeDate='2026-11-16T10:00:00',priceWithDisc=200,finishedPrice=160,spp=20)
    latest={**first,'lastChangeDate':'2026-11-17T10:00:00','finishedPrice':150,'spp':25}
    pages=iter([[first],[latest],[]])
    async def request(*a,**kw):return {'ok':True,'data':next(pages)}
    async def no_wait(*a):pass
    monkeypatch.setattr(server.client,'call_spec',request)
    monkeypatch.setattr('readonly_mcp.wb_order_prices.asyncio.sleep',no_wait)
    result=asyncio.run(collect_order_prices(date(2026,11,16),date(2026,11,17)))
    assert result['days'][0]['price_sample_units']==1
    assert result['days'][0]['spp_percent']=='25'
    assert result['updated_order_revisions']==1
