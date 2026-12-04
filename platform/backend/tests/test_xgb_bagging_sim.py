"""배깅 모의 스크립트(X1): 작은 합성 CSV로 형식·합격 판정 확인."""
from __future__ import annotations

import csv
import json

import pytest

pytest.importorskip("pandas")
pytest.importorskip("sklearn")
np = pytest.importorskip("numpy")
pytest.importorskip("xgboost")

from scripts import xgb_bagging_sim as sim  # noqa: E402


def _write_csv(path, rows_per_region: int = 30):
    rng = np.random.default_rng(3)
    regions = [r for names in sim.SILOS.values() for r in names[:1]]
    header = ["시도", *sim.FEATURES, sim.LABEL, "기타"]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for region in regions:
            for i in range(rows_per_region):
                values = {c: int(rng.integers(1, 6)) for c in sim.FEATURES}
                values.update(성별="남" if i % 2 else "여", 학교급=["초", "중", "고"][i % 3])
                label = sim.CLASSES[0] if i % 4 else sim.CLASSES[1 + (i // 4) % 3]
                writer.writerow([region, *(values[c] for c in sim.FEATURES), label, "x"])
            writer.writerow([region, *([""] * len(sim.FEATURES)), sim.CLASSES[0], "x"])  # 결측 행은 빠짐


def test_sample_run_passes_format_checks(tmp_path, capsys):
    source = tmp_path / "raw.csv"
    _write_csv(source)
    out = tmp_path / "out"
    assert sim.main(["--csv", str(source), "--out", str(out), "--rounds", "2", "--sample-per-silo", "25"]) == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["passed"] and summary["trees"] == 2 * 6 * 2 * 4
    assert "baseline_matches_0.6579" not in summary["checks"]
    assert summary["silos"]["silo-1"] == {"train": 20, "test": 5}
    rows = list(csv.DictReader((out / "metrics.csv").open(encoding="utf-8")))
    assert [r["contributors"] for r in rows] == ["6", "6"]
    assert (out / "model.json").read_bytes()
    assert '"passed": true' in capsys.readouterr().out


def test_full_run_checks_baseline(tmp_path):
    source = tmp_path / "raw.csv"
    _write_csv(source)
    out = tmp_path / "out"
    assert sim.main(["--csv", str(source), "--out", str(out), "--rounds", "1"]) == 1
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["checks"]["baseline_matches_0.6579"] is False


def test_judge_flags_missing_contributor_and_gaps():
    history = [{"contributors": 5, "margin_gap": 0.0, "mlogloss": 1.0},
               {"contributors": 6, "margin_gap": 2e-6, "mlogloss": 1.1}]
    checks = sim.judge(history, trees=96, reopen=0.0, baseline=0.6579, rounds=2, full_run=True)
    assert checks == {"all_silos_every_round": False, "margin_gap_le_1e-6": False, "tree_count": True,
                      "reopen_gap_le_1e-6": True, "mlogloss_last_lt_first": False,
                      "baseline_matches_0.6579": True}


def test_silo_learning_rate_divided_by_participants():
    assert sim.silo_params(6)["eta"] == pytest.approx(0.05)
    assert sim.PARAMS["eta"] == 0.3
