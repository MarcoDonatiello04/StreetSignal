from app.schemas.report import GeoJSONPoint, ReportCreate
from app.services.reports_service import compute_geo_cell, create_report


def test_compute_geo_cell_uses_lat_lon_order():
    # Napoli: GeoJSON [longitudine, latitudine] = [14.2681, 40.8518]
    assert compute_geo_cell(14.2681, 40.8518) == "sr60ks"
    assert compute_geo_cell(14.2681, 40.8518, precision=7) == "sr60ksv"


def test_create_report_populates_geo_cell():
    payload = ReportCreate(
        eventType="accident",
        severity="high",
        location=GeoJSONPoint(coordinates=[14.2681, 40.8518]),
    )

    report = create_report(payload)

    assert report.geoCell == "sr60ks"
    assert report.ttl == 7200
    assert report.status == "active"
    assert report.isVerified is False
