"""Pagination walker correctness — all offline with a fake client.

Covers review findings:
  - offset paging must not stop early when the server caps page size below the
    requested limit (silent data loss);
  - a non-numeric total/page_count must not crash the walk with ValueError.
"""
from __future__ import annotations

import asyncio

from core.paginate import fetch_all
from core.registry import EndpointSpec


class _FakeClient:
    """Serves canned pages. Records the offsets/pages requested."""
    def __init__(self, responder):
        self._responder = responder

    async def call_spec(self, spec, *, path_values=None, query=None, json_body=None):
        loc = query or {} if spec.method.upper() == "GET" else (json_body or {})
        return {"ok": True, "status": 200, "data": self._responder(loc)}


def _offset_spec():
    return EndpointSpec(operation_id="op", method="GET",
                        host="h", path="/x", pagination="offset",
                        items_path="items")


def test_offset_does_not_stop_when_server_caps_page_size():
    """Walker asks for limit=1000; server hands back at most 100 per page.
    All 250 rows must be collected, not just the first 100."""
    TOTAL = 250
    SERVER_CAP = 100
    rows = list(range(TOTAL))

    def responder(loc):
        offset = loc.get("offset", 0)
        limit = min(loc.get("limit", 0), SERVER_CAP)
        return {"items": rows[offset:offset + limit]}

    out = asyncio.run(fetch_all(_FakeClient(responder), _offset_spec(), limit=1000))
    assert out["ok"] is True
    assert out["total_fetched"] == TOTAL, out["total_fetched"]
    assert out["truncated"] is False


def test_offset_stops_on_empty_page():
    rows = list(range(30))

    def responder(loc):
        offset = loc.get("offset", 0)
        limit = loc.get("limit", 1000)
        return {"items": rows[offset:offset + limit]}

    out = asyncio.run(fetch_all(_FakeClient(responder), _offset_spec(), limit=1000))
    assert out["total_fetched"] == 30


def test_missing_array_is_not_reported_as_empty_complete_data():
    out = asyncio.run(fetch_all(_FakeClient(lambda loc: {'unexpected': []}), _offset_spec()))
    assert out['ok'] is False


def test_repeated_cursor_is_incomplete_when_total_is_not_reached():
    spec = EndpointSpec(operation_id='op', method='POST', host='h', path='/x',
                        pagination='cursor', items_path='items')
    out = asyncio.run(fetch_all(_FakeClient(lambda loc: {
        'items': [1], 'cursor': 'stuck', 'total': 100}), spec))
    assert out['truncated'] is True


def test_cursor_nonnumeric_total_does_not_crash():
    spec = EndpointSpec(operation_id="op", method="POST", host="h", path="/x",
                        pagination="cursor", items_path="items")
    pages = [
        {"items": [1, 2], "cursor": "c1", "total": "lots"},   # bad total
        {"items": [3], "cursor": "", "total": "lots"},
    ]
    seq = iter(pages)

    def responder(loc):
        return next(seq)

    out = asyncio.run(fetch_all(_FakeClient(responder), spec, limit=100))
    assert out["ok"] is True
    assert out["total_fetched"] == 3


def test_page_style_nonnumeric_page_count_does_not_crash():
    spec = EndpointSpec(operation_id="op", method="POST", host="h", path="/x",
                        pagination="page", items_path="items")
    pages = [
        {"items": [1, 2], "page_count": "many"},
        {"items": [], "page_count": "many"},
    ]
    seq = iter(pages)

    def responder(loc):
        return next(seq)

    out = asyncio.run(fetch_all(_FakeClient(responder), spec, limit=100))
    assert out["ok"] is True
    assert out["total_fetched"] == 2


def test_ozon_cursor_prefers_total_items_over_deprecated_total():
    spec=EndpointSpec(operation_id='ozon_stocks_info',method='POST',host='h',path='/v4/product/info/stocks',pagination='cursor',items_path='items')
    pages=iter([{'items':[1],'cursor':'next','total':1,'total_items':2},{'items':[2],'cursor':'','total_items':2}])
    out=asyncio.run(fetch_all(_FakeClient(lambda loc:next(pages)),spec))
    assert out['items']==[1,2] and out['truncated'] is False


def test_ozon_cursor_missing_total_with_total_items_detects_short_export():
    spec=EndpointSpec(operation_id='ozon_prices_get',method='POST',host='h',path='/v5/product/info/prices',pagination='cursor',items_path='items')
    out=asyncio.run(fetch_all(_FakeClient(lambda loc:{'items':[1],'cursor':'','total_items':2}),spec))
    assert out['truncated'] is True


def test_ozon_product_list_checks_nested_total_items():
    spec=EndpointSpec(operation_id='ozon_product_list',method='POST',host='h',path='/v3/product/list',pagination='last_id',items_path='result.items')
    out=asyncio.run(fetch_all(_FakeClient(lambda loc:{'result':{'items':[1],'last_id':'','total_items':2}}),spec))
    assert out['truncated'] is True


def test_empty_page_cannot_confirm_total_items_not_reached():
    spec=EndpointSpec(operation_id='ozon_stocks_info',method='POST',host='h',path='/v4/product/info/stocks',pagination='cursor',items_path='items')
    out=asyncio.run(fetch_all(_FakeClient(lambda loc:{'items':[],'cursor':'','total_items':2}),spec))
    assert out['truncated'] is True


def test_ozon_product_list_without_old_total_fetches_all_pages():
    spec=EndpointSpec(operation_id='ozon_product_list',method='POST',host='h',path='/v3/product/list',pagination='last_id',items_path='result.items')
    pages=iter([{'result':{'items':[1],'last_id':'next','total_items':2}},{'result':{'items':[2],'last_id':'end','total_items':2}}])
    out=asyncio.run(fetch_all(_FakeClient(lambda loc:next(pages)),spec))
    assert out['items']==[1,2] and out['truncated'] is False


def test_total_items_is_retained_when_terminal_page_omits_counter():
    spec=EndpointSpec(operation_id='ozon_stocks_info',method='POST',host='h',path='/v4/product/info/stocks',pagination='cursor',items_path='items')
    pages=iter([{'items':[1],'cursor':'next','total_items':2},{'items':[],'cursor':''}])
    out=asyncio.run(fetch_all(_FakeClient(lambda loc:next(pages)),spec))
    assert out['truncated'] is True
