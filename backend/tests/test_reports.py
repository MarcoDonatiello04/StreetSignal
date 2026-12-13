import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError
from fastapi import HTTPException

from app.database import cosmos_operations
from app.routes.reports import add_report
from app.schemas.report import GeoJSONPoint, ReportCreate, Road


def _sample_report_create() -> ReportCreate:
    return ReportCreate(
        eventType="accident",
        severity="high",
        direction="northbound",
        description="Mario Rossi ha visto un incidente con targa AB123CD",
        road=Road(name="Via Roma", section="Centro", kilometer=12.5),
        location=GeoJSONPoint(coordinates=(12.4964, 41.9028)),
        photoUrl="https://example.com/private/photo-user-123.jpg",
    )


def test_add_report_persists_full_data_but_logs_only_operational_metadata(caplog):
    payload = _sample_report_create()
    saved_items = []

    async def fake_create_item(item: dict):
        saved_items.append(item)
        return item

    with (
        patch("app.routes.reports.create_item", side_effect=fake_create_item),
        caplog.at_level(logging.INFO, logger="uvicorn.error"),
    ):
        report = asyncio.run(add_report(payload))

    assert len(saved_items) == 1
    assert saved_items[0]["UserId"] == report.UserId
    assert saved_items[0]["description"] == payload.description
    assert saved_items[0]["photoUrl"] == str(payload.photoUrl)

    log_text = caplog.text
    assert report.id in log_text
    assert "accident" in log_text
    assert "high" in log_text
    assert report.UserId not in log_text
    assert "Mario Rossi" not in log_text
    assert "AB123CD" not in log_text
    assert "photo-user-123.jpg" not in log_text
    assert "Via Roma" not in log_text
    assert "41.9028" not in log_text
    assert "12.4964" not in log_text


def test_add_report_error_log_omits_sensitive_fields(caplog):
    payload = _sample_report_create()

    with (
        patch(
            "app.routes.reports.create_item",
            side_effect=RuntimeError("Errore su description='Mario Rossi' userId='u-42'"),
        ),
        caplog.at_level(logging.ERROR, logger="uvicorn.error"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(add_report(payload))

    assert exc_info.value.status_code == 500
    log_text = caplog.text
    assert "RuntimeError" in log_text
    assert "Mario Rossi" not in log_text
    assert "u-42" not in log_text
    assert "photo-user-123.jpg" not in log_text


def test_cosmos_operations_error_logs_omit_exception_payload(caplog):
    fake_container = MagicMock()
    fake_container.create_item = AsyncMock(
        side_effect=CosmosHttpResponseError(
            status_code=400,
            message="Body conteneva userId=u-99 description=Segreto photoUrl=https://x.test/p.jpg",
        )
    )

    with (
        patch("app.database.cosmos_operations.get_container", return_value=fake_container),
        caplog.at_level(logging.ERROR, logger="uvicorn.error"),
    ):
        with pytest.raises(CosmosHttpResponseError):
            asyncio.run(cosmos_operations.create_item({"id": "rep-1"}))

    log_text = caplog.text
    assert "create_item" in log_text
    assert "CosmosHttpResponseError" in log_text
    assert "status_code=400" in log_text
    assert "u-99" not in log_text
    assert "Segreto" not in log_text
    assert "https://x.test/p.jpg" not in log_text
