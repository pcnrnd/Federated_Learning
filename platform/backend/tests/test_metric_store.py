"""메트릭 스토어 단위 테스트"""
from __future__ import annotations

import pytest

from models.monitoring_schemas import MetricIngest
from services import metric_store


def _sample(value: float, ts: str = "2026-05-14T00:00:00Z") -> MetricIngest:
    return MetricIngest(
        node_id="silo-2",
        model_name="alpha",
        version="1.0.0",
        metric="accuracy",
        value=value,
        timestamp=ts,
    )


@pytest.mark.unit
def test_ingest_then_query_returns_in_chronological_order():
    metric_store.ingest(_sample(0.9, "2026-05-14T00:00:02Z"))
    metric_store.ingest(_sample(0.8, "2026-05-14T00:00:00Z"))
    metric_store.ingest(_sample(0.95, "2026-05-14T00:00:01Z"))

    results, total = metric_store.query(model_name="alpha", version="1.0.0", metric="accuracy")

    assert total == 3
    assert [s.value for s in results] == [0.8, 0.95, 0.9]


@pytest.mark.unit
def test_query_pages_latest_500_samples_in_chronological_order():
    for i in reversed(range(502)):
        metric_store.ingest(_sample(i, f"2026-05-14T00:{i // 60:02d}:{i % 60:02d}Z"))

    latest, total = metric_store.query(metric="accuracy", limit=500, recent=True)
    older, _ = metric_store.query(metric="accuracy", offset=500, limit=500, recent=True)

    assert total == 502
    assert [sample.value for sample in latest] == list(range(2, 502))
    assert [sample.value for sample in older] == [0, 1]


@pytest.fixture
def metrics_api():
    from fastapi.testclient import TestClient
    from main import app

    for i in reversed(range(501)):
        metric_store.ingest(_sample(i, f"2026-05-14T00:{i // 60:02d}:{i % 60:02d}Z"))
    return TestClient(app)


@pytest.mark.unit
def test_chart_window_ends_with_latest_sample(metrics_api):
    response = metrics_api.get("/api/monitoring/metrics?recent=true&metric=accuracy&limit=500")
    assert response.status_code == 200
    assert [item["value"] for item in response.json()["items"]] == list(range(1, 501))


@pytest.mark.unit
def test_default_metric_pages_are_consecutive(metrics_api):
    url = "/api/monitoring/metrics?metric=accuracy&limit=200"
    pages = [metrics_api.get(f"{url}&offset={offset}").json() for offset in (0, 200)]
    assert [item["value"] for page in pages for item in page["items"]] == list(range(400))


@pytest.mark.unit
def test_total_includes_all_filtered_samples_even_past_end(metrics_api):
    for recent in ("true", "false"):
        page = metrics_api.get(f"/api/monitoring/metrics?metric=accuracy&recent={recent}&offset=501").json()
        assert page["items"] == []
        assert page["total"] == 501


@pytest.mark.unit
def test_query_filters_by_node():
    metric_store.ingest(_sample(0.9))
    other = _sample(0.7).model_copy(update={"node_id": "silo-3"})
    metric_store.ingest(other)

    silo3, total = metric_store.query(node_id="silo-3")

    assert total == 1
    assert len(silo3) == 1
    assert silo3[0].value == 0.7


@pytest.mark.unit
def test_aggregate_returns_mean_min_max_count():
    for v in (0.5, 0.7, 0.9):
        metric_store.ingest(_sample(v))

    agg = metric_store.aggregate(model_name="alpha", version="1.0.0", metric="accuracy")

    assert agg["count"] == 3
    assert agg["min"] == 0.5
    assert agg["max"] == 0.9
    assert agg["mean"] == pytest.approx(0.7)


@pytest.mark.unit
def test_aggregate_empty_does_not_crash():
    agg = metric_store.aggregate(model_name="x", version="1.0.0", metric="accuracy")
    assert agg == {"count": 0, "mean": 0.0, "min": 0.0, "max": 0.0}


@pytest.mark.unit
def test_latest_returns_most_recent_sample():
    metric_store.ingest(_sample(0.5, "2026-05-14T00:00:00Z"))
    metric_store.ingest(_sample(0.6, "2026-05-14T00:00:05Z"))

    latest = metric_store.latest(model_name="alpha", version="1.0.0", metric="accuracy")

    assert latest is not None
    assert latest.value == 0.6
