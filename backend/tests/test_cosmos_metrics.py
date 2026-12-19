import asyncio
import base64
import json
import logging

import pytest

from app.database import cosmos_operations
from app.database.cosmos_metrics import (
    CosmosMetricsHook,
    detect_suboptimal_index_usage,
    parse_index_metrics,
    parse_query_metrics,
)


def test_parse_query_metrics_and_missing_values():
    raw = (
        "totalExecutionTimeInMs=1.42;queryCompileTimeInMs=0.15;"
        "retrievedDocumentCount=4;retrievedDocumentSize=1280;"
        "outputDocumentCount=2;outputDocumentSize=640;indexUtilizationRatio=1.00"
    )
    parsed = parse_query_metrics(raw)
    assert parsed["totalExecutionTimeInMs"] == 1.42
    assert parsed["retrievedDocumentCount"] == 4
    assert parsed["outputDocumentCount"] == 2
    assert parsed["retrievedDocumentSize"] == 1280
    assert parsed["outputDocumentSize"] == 640
    assert parse_query_metrics(None) == {}
    assert parse_query_metrics("") == {}


def test_parse_index_metrics_dict_and_base64():
    payload = {
        "UtilizedSingleIndexes": [{"IndexSpec": "/geoCell/?"}],
        "PotentialSingleIndexes": [{"IndexSpec": "/severity/?"}],
    }
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")

    assert parse_index_metrics(payload) == payload
    assert parse_index_metrics(encoded) == payload
    assert parse_index_metrics("not-valid-base64!") == {}

    findings = detect_suboptimal_index_usage(payload)
    assert len(findings) == 1
    assert "Indice singolo potenziale suggerito" in findings[0]


class _FakeAsyncPaged:
    def __init__(self, pages, response_hook):
        self._pages = pages
        self._response_hook = response_hook

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        if self._response_hook and hasattr(self._response_hook, "clear"):
            self._response_hook.clear()
        for headers, docs in self._pages:
            if self._response_hook:
                self._response_hook(headers, docs)
            for doc in docs:
                yield doc


class _FakeContainer:
    def __init__(self):
        self.last_query_kwargs = []

    async def create_item(self, body, response_hook=None):
        if response_hook:
            response_hook({"x-ms-request-charge": "6.29"}, body)
        return body

    async def read_item(self, item, partition_key, response_hook=None):
        doc = {"id": item, "geoCell": partition_key}
        if response_hook:
            response_hook({"x-ms-request-charge": "1.00"}, doc)
        return doc

    async def delete_item(self, item, partition_key, response_hook=None):
        if response_hook:
            response_hook({"x-ms-request-charge": "6.43"}, None)

    def query_items(self, **kwargs):
        self.last_query_kwargs.append(kwargs)
        pk = kwargs.get("partition_key")
        hook = kwargs.get("response_hook")
        if pk == "sr2yk6":
            pages = [
                (
                    {
                        "x-ms-request-charge": "2.81",
                        "x-ms-documentdb-query-metrics": "totalExecutionTimeInMs=0.95;retrievedDocumentCount=2;outputDocumentCount=2",
                    },
                    [{"id": "1", "geoCell": "sr2yk6"}, {"id": "2", "geoCell": "sr2yk6"}],
                )
            ]
        elif pk == "sr2yk7":
            pages = [
                (
                    {
                        "x-ms-request-charge": "2.45",
                        "x-ms-documentdb-query-metrics": "totalExecutionTimeInMs=0.61;retrievedDocumentCount=0;outputDocumentCount=0",
                    },
                    [],
                )
            ]
        else:
            pages = [
                (
                    {
                        "x-ms-request-charge": "2.50",
                        "x-ms-documentdb-query-metrics": "totalExecutionTimeInMs=1.10;retrievedDocumentCount=1;outputDocumentCount=1",
                        "x-ms-cosmos-index-utilization": {
                            "UtilizedIndexes": [],
                            "PotentialIndexes": [{"IndexSpec": "/status/?"}],
                        },
                    },
                    [{"id": "1"}],
                ),
                (
                    {
                        "x-ms-request-charge": "1.75",
                        "x-ms-documentdb-query-metrics": "totalExecutionTimeInMs=0.80;retrievedDocumentCount=1;outputDocumentCount=1",
                    },
                    [{"id": "2"}],
                ),
            ]
        return _FakeAsyncPaged(pages, hook)


def test_crud_and_query_metrics_logging(monkeypatch, caplog):
    fake_container = _FakeContainer()
    monkeypatch.setattr(cosmos_operations, "get_container", lambda name="reports": fake_container)

    async def _run():
        await cosmos_operations.create_item({"id": "1", "geoCell": "sr2yk6"})
        await cosmos_operations.get_item("1", "sr2yk6")
        await cosmos_operations.delete_item("1", "sr2yk6")

        docs = await cosmos_operations.query_items(
            "SELECT * FROM c",
            populate_query_metrics=True,
            populate_index_metrics=True,
        )
        assert len(docs) == 2

        geo_docs = await cosmos_operations.get_items_by_geocells(
            ["sr2yk6", "sr2yk7", "sr2yk6"],
            populate_query_metrics=True,
            populate_index_metrics=False,
        )
        assert len(geo_docs) == 2

    with caplog.at_level(logging.INFO, logger="app.database"):
        asyncio.run(_run())

    messages = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "CREATE | partition_key=sr2yk6 | RU consumate: 6.29" in messages
    assert "READ | partition_key=sr2yk6 | RU consumate: 1.00" in messages
    assert "DELETE | partition_key=sr2yk6 | RU consumate: 6.43" in messages
    assert "QUERY (cross-partition) | RU totali: 4.25 | Richieste HTTP: 2 | Documenti: 2" in messages
    assert "INDEX_WARNING (cross-partition | http_req=1)" in messages
    assert "GET_ITEMS_BY_GEOCELLS | Query eseguite: 2 | Documenti totali: 2 | RU totali: 5.26" in messages
    assert "{'sr2yk6': 2.81, 'sr2yk7': 2.45}" in messages
