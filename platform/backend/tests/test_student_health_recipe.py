"""학생건강 규칙 student-health-hvc 1.0.0(C2)·매핑 원천 경로 일반화·실측 스크립트(C3)."""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import pytest

from models.cleaning_schemas import CleaningRecipeRequest
from scripts import measure_cleaning
from services.cleaning_recipes import validate_mapping_usage, validate_step_params
from silo_sdk import cleaning_output, synthetic

BACKEND = Path(__file__).resolve().parents[1]
RECIPE_PATH = BACKEND / "scripts" / "recipes" / "student-health-hvc-1.0.0.json"
CONTRACT = BACKEND / "tests" / "contracts" / "cleaning_steps.json"
BODY = ["학생키", "시도", "학교급", "학년", "성별", "키", "몸무게", "체질량지수"]
SURVEY = ["학생키", "라면", "음료수", "패스트푸드", "육류", "우유유제품", "과일", "채소김치제외", "아침식사",
          "주3회이상운동", "하루수면량"]


def _recipe() -> dict:
    return json.loads(RECIPE_PATH.read_text(encoding="utf-8"))


def _write(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def _silo_sources(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _write(folder / "body_elementary.csv", BODY, [["S1", "서울", "초", "4", "남", "140.1", "35.2", "정상"],
                                                  ["S2", "서울", "초", "2", "여", "120", "22", "저체중"]])
    _write(folder / "body_middle.csv", BODY, [["S3", "서울", "중", "1", "여", "155", "60", "비만"]])
    _write(folder / "body_high.csv", BODY, [["S4", "서울", "고", "1", "남", "172", "65", "과체중"]])
    _write(folder / "survey.csv", SURVEY, [["S1", "1", "2", "3", "4", "3", "2", "1", "1", "", "4"],
                                           ["S3", "2", "2", "2", "3", "3", "3", "3", "1", "1", "3"],
                                           ["S4", "1", "1", "1", "1", "1", "1", "1", "1", "2", "5"]])
    _write(folder / "bp_records.csv", ["학생키", "검사항목", "값", "단위", "검진일"],
           [["S1", "수축기혈압", "102", "mmHg", "2025-05-14"], ["S1", "이완기혈압", "64", "mmHg", "2025-05-14"],
            ["S3", "수축기혈압", "110", "mmHg", "2025-05-15"], ["S3", "이완기혈압", "70", "mmHg", "2025-05-15"],
            ["S4", "수축기혈압", "120", "mmHg", "2025-05-16"], ["S9", "수축기혈압", "99", "mmHg", "2025-05-16"]])


def test_recipe_registrable_and_matches_step_contract():
    recipe = _recipe()
    request = CleaningRecipeRequest.model_validate(recipe)
    assert (request.name, request.version) == ("student-health-hvc", "1.0.0")
    formats = {name: src.format for name, src in request.mapping.sources.items()}
    contract = {entry["type"]: entry for entry in json.loads(CONTRACT.read_text(encoding="utf-8"))}
    assert [s["type"] for s in recipe["steps"]] == ["map_schema", "union_sources", "join_sources",
                                                   "parse_records", "reconcile", "validate_schema"]
    for step in recipe["steps"]:
        validate_step_params(step["type"], step["params"])
        validate_mapping_usage(step["type"], step["params"], formats)
        specs = {p["name"]: p for p in contract[step["type"]]["params"]}
        assert set(step["params"]) <= set(specs), step["type"]
        assert {n for n, p in specs.items() if p["required"]} <= set(step["params"]), step["type"]


def test_source_paths_generalize_mapping_sources(tmp_path):
    synthetic.ensure_sources("silo-1", tmp_path)
    paths = cleaning_output.source_paths(str(tmp_path), {}, {"mapping": synthetic.HVC_MAPPING})
    assert paths == {name: tmp_path / filename for name, filename in synthetic.SOURCE_FILES.items()}
    _silo_sources(tmp_path / "student")
    paths = cleaning_output.source_paths(str(tmp_path / "student"), {}, _recipe())
    assert sorted(p.name for p in paths.values()) == ["body_elementary.csv", "body_high.csv", "body_middle.csv",
                                                       "bp_records.csv", "survey.csv"]
    assert cleaning_output.source_paths(str(tmp_path), {"dataset_label": "entity"}, {}) == {
        "rows": tmp_path / "entity.csv"}
    for bad in ("", "..", "a/b"):
        with pytest.raises(ValueError):
            cleaning_output.local_file(str(tmp_path), bad)
    with pytest.raises(FileNotFoundError):
        cleaning_output.source_paths(str(tmp_path), {}, {"mapping": {"sources": {"absent": {}}}})


def _execute(folder: Path, silo: str) -> dict:
    job = {"job_id": "job-1", "generation": 0, "partitions": 4, "parallelism": 2}
    return cleaning_output.execute(str(folder), silo, job, {"shard_index": 0, "attempt_id": "a1"}, _recipe())


def test_recipe_runs_on_student_sources(tmp_path):
    _silo_sources(tmp_path)
    manifest = _execute(tmp_path, "silo-1")
    rows, _ = cleaning_output.load_output(str(tmp_path), manifest)
    assert manifest["rows_in"] == 4 + 3 + 6 and manifest["rows_out"] == 2  # S2 설문 없음, S4 이완기 없음
    assert set(manifest["source_names"]) == {"body_elementary", "body_middle", "body_high", "survey", "bp_records"}
    s3 = next(r for r in rows if r["학생키"] == "S3")
    assert (s3["학년"], s3["학교급"], s3["성별"], s3["체질량지수"], s3["수축기혈압"]) == (7, 2, 2, 3, 110.0)
    assert "주3회이상운동" not in s3
    assert manifest["step_counters"]["reconcile.orphans"] == 1


def test_flower_dry_run_reads_student_sources_like_execute(tmp_path):
    from silo_sdk import cleaning_flower_runner

    _silo_sources(tmp_path)
    counts = cleaning_flower_runner.dry_run_counts(str(tmp_path), {"partitions": 4, "parallelism": 2}, _recipe())
    manifest = _execute(tmp_path, "silo-1")
    assert (counts["rows_in"], counts["rows_out"]) == (manifest["rows_in"], manifest["rows_out"]) == (13, 2)
    assert counts["step_counters"] == manifest["step_counters"]


def test_measure_prerun_and_compare(tmp_path):
    split, root = tmp_path / "split", tmp_path / "root"
    for silo in measure_cleaning.SILOS:
        _silo_sources(split / silo)
        shutil.copytree(split / silo, root / silo)
        output = cleaning_output.output_path(str(root / silo), _execute(root / silo, silo)["output_id"])
        readback = {"sha256": cleaning_output.digest((output / "rows.json").read_bytes())}
        (output / "hdfs_readback.json").write_text(json.dumps(readback), encoding="utf-8")
    recipe = str(RECIPE_PATH)
    expected = tmp_path / "expected.json"
    assert measure_cleaning.main(["prerun", "--split", str(split), "--recipe", recipe, "--out", str(expected)]) == 0
    assert json.loads(expected.read_text(encoding="utf-8"))["rows_out_total"] == 12
    flower, rest = tmp_path / "flower.json", tmp_path / "rest.json"
    common = ["--data-root", str(root), "--expected", str(expected), "--require-hdfs"]
    assert measure_cleaning.main(["measure", "--transport", "flower", "--out", str(flower), *common]) == 0
    assert measure_cleaning.main(["measure", "--transport", "rest", "--out", str(rest), "--job-id", "job-1",
                                  *common]) == 0
    assert measure_cleaning.main(["compare", str(flower), str(rest)]) == 0
    changed = json.loads(rest.read_text(encoding="utf-8"))
    changed["silos"]["silo-2"]["rows_out"] = 3
    rest.write_text(json.dumps(changed), encoding="utf-8")
    assert measure_cleaning.main(["compare", str(flower), str(rest)]) == 1


def test_measure_fails_on_hdfs_mismatch_and_missing_manifest(tmp_path, capsys):
    split, root = tmp_path / "split", tmp_path / "root"
    for silo in measure_cleaning.SILOS:
        _silo_sources(split / silo)
        shutil.copytree(split / silo, root / silo)
        output = cleaning_output.output_path(str(root / silo), _execute(root / silo, silo)["output_id"])
        (output / "hdfs_readback.json").write_text(json.dumps({"sha256": "0" * 64}), encoding="utf-8")
    expected = tmp_path / "expected.json"
    measure_cleaning.main(["prerun", "--split", str(split), "--recipe", str(RECIPE_PATH), "--out", str(expected)])
    out = tmp_path / "m.json"
    args = ["measure", "--transport", "flower", "--data-root", str(root), "--expected", str(expected), "--out", str(out)]
    assert measure_cleaning.main(args) == 1
    assert json.loads(out.read_text(encoding="utf-8"))["silos"]["silo-1"]["checks"]["hdfs_readback"] is False
    assert measure_cleaning.main([*args, "--job-id", "other"]) == 1
    assert "manifest가 0개" in capsys.readouterr().out
