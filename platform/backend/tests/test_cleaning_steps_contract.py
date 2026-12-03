"""GET /api/cleaning-recipes/steps 약속 — 응답이 예시 JSON 고정본과 같고 형식이 맞는지"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from models.cleaning_schemas import StepCatalogEntry

CONTRACT = Path(__file__).parent / "contracts" / "cleaning_steps.json"


@pytest.mark.unit
def test_steps_endpoint_matches_contract_fixture():
    from main import app

    resp = TestClient(app).get("/api/cleaning-recipes/steps")

    assert resp.status_code == 200
    body = resp.json()
    assert body == json.loads(CONTRACT.read_text(encoding="utf-8"))
    entries = [StepCatalogEntry.model_validate(item) for item in body]
    assert len(entries) == 14
    assert [e.group for e in entries] == ["integration"] * 6 + ["basic"] * 8
    for entry in entries:
        assert entry.label and entry.summary and entry.report_label and entry.counters
        for param in entry.params:
            assert param.label
            assert (param.type == "choice") == bool(param.allowed)
