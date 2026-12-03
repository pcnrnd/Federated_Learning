"""학생건강 HVC 사일로 분할 스크립트(scripts/split_student_health.py)

- split: 사일로별 5개 파일·매니페스트(행 수·sha256), 값·헤더 보존
- verify: 일치 확인 / 변조·누락 검출
- 오류: 미지정 시도, 짝 없는 학생키, --expect-total 불일치 → exit 1
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from scripts import split_student_health as shs

BODY_HEADER = ["학생키", "시도", "학교급", "학년", "성별", "키", "몸무게", "체질량지수"]
SURVEY_HEADER = [
    "학생키", "라면", "음료수", "패스트푸드", "육류", "우유유제품",
    "과일", "채소김치제외", "아침식사", "주3회이상운동", "하루수면량",
]
BP_HEADER = ["학생키", "검사항목", "값", "단위", "검진일"]


def _write(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def _read(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.reader(fh))


def _fixture(src: Path, *, region: str = "부산", extra_key: str | None = None) -> None:
    src.mkdir()
    _write(src / "수평_초등_신체발달.csv", BODY_HEADER, [
        ["S1", "서울", "초", "1", "여", "123", "25.1", "정상"],
        ["S2", "경기", "초", "2", "남", "130.5", "30", "과체중"],
    ])
    _write(src / "수평_중등_신체발달.csv", BODY_HEADER, [
        ["S3", "인천", "중", "1", "여", "150", "40.2", "정상"],
    ])
    _write(src / "수평_고등_신체발달.csv", BODY_HEADER, [
        ["S4", region, "고", "3", "남", "175", "70", "정상"],
    ])
    survey_keys = ["S1", "S2", "S4"] + ([extra_key] if extra_key else [])
    _write(src / "수직_건강조사설문_라면수면응답.csv", SURVEY_HEADER,
           [[k, "1", "2", "1", "3", "3", "4", "4", "1", "1", "4"] for k in survey_keys])
    _write(src / "교차_건강검진_혈압기록.csv", BP_HEADER, [
        ["S1", "수축기혈압", "102", "mmHg", "2025-05-14"],
        ["S3", "이완기혈압", "64", "mmHg", "2025-05-14"],
        ["S3", "수축기혈압", "110", "mmHg", "2025-05-14"],
    ])
    # 사용하지 않는 6번째 파일
    (src / "수직_신체발달_전체.csv").write_text("무시\n", encoding="utf-8-sig")


@pytest.fixture()
def split_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[Path, Path, dict]:
    src, out = tmp_path / "src", tmp_path / "out"
    _fixture(src)
    assert shs.main(["split", "--src", str(src), "--out", str(out), "--expect-total", "10"]) == 0
    summary = json.loads(capsys.readouterr().out)
    return src, out, summary


def test_split_writes_counts_and_hashes(split_out: tuple[Path, Path, dict]) -> None:
    src, out, summary = split_out
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["dataset"] == "student-health-hvc"
    assert manifest["rows_total"] == 10 == summary["rows_total"]
    assert manifest["silos"]["silo-1"]["rows"] == {"body": 1, "survey": 1, "bp_records": 1, "total": 3}
    assert manifest["silos"]["silo-2"]["rows"] == {"body": 2, "survey": 1, "bp_records": 2, "total": 5}
    assert manifest["silos"]["silo-6"]["rows"] == {"body": 1, "survey": 1, "bp_records": 0, "total": 2}
    assert manifest["silos"]["silo-3"]["rows"]["total"] == 0
    assert summary["silos"]["silo-2"]["total"] == 5
    assert manifest["silos"]["silo-2"]["regions"] == ["경기", "인천"]

    src_bp = manifest["sources"]["bp_records"]
    assert src_bp["original"] == "교차_건강검진_혈압기록.csv"
    assert src_bp["rows"] == 3
    assert src_bp["sha256"] == hashlib.sha256((src / src_bp["original"]).read_bytes()).hexdigest()

    for silo in shs.SILOS:
        files = manifest["silos"][silo]["files"]
        assert set(files) == set(shs.SOURCES)
        for name, entry in files.items():
            path = out / entry["path"]
            assert entry["path"] == f"{silo}/{name}.csv"
            assert entry["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
            assert entry["rows"] == len(_read(path)) - 1
            assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_split_preserves_header_values_and_order(split_out: tuple[Path, Path, dict]) -> None:
    _, out, _ = split_out
    assert _read(out / "silo-2" / "body_elementary.csv") == [
        BODY_HEADER, ["S2", "경기", "초", "2", "남", "130.5", "30", "과체중"],
    ]
    assert _read(out / "silo-2" / "bp_records.csv") == [
        BP_HEADER,
        ["S3", "이완기혈압", "64", "mmHg", "2025-05-14"],
        ["S3", "수축기혈압", "110", "mmHg", "2025-05-14"],
    ]
    assert _read(out / "silo-3" / "survey.csv") == [SURVEY_HEADER]


def test_verify_ok(split_out: tuple[Path, Path, dict], capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = split_out
    assert shs.main(["verify", "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "mismatches": []}


def test_verify_detects_modified_and_missing(
    split_out: tuple[Path, Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, out, _ = split_out
    target = out / "silo-1" / "survey.csv"
    with target.open("a", encoding="utf-8", newline="") as fh:
        fh.write("S9,1,1,1,1,1,1,1,1,1,1\r\n")
    (out / "silo-6" / "body_high.csv").unlink()

    assert shs.main(["verify", "--out", str(out)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False
    found = {(m["path"], m["field"]) for m in result["mismatches"]}
    assert found == {
        ("silo-1/survey.csv", "sha256"),
        ("silo-1/survey.csv", "rows"),
        ("silo-6/body_high.csv", "exists"),
    }


def test_unknown_region_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src, out = tmp_path / "src", tmp_path / "out"
    _fixture(src, region="평양")
    assert shs.main(["split", "--src", str(src), "--out", str(out)]) == 1
    assert "시도" in capsys.readouterr().err
    assert not out.exists()


def test_unmatched_student_key_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src, out = tmp_path / "src", tmp_path / "out"
    _fixture(src, extra_key="S999")
    assert shs.main(["split", "--src", str(src), "--out", str(out)]) == 1
    assert "학생키" in capsys.readouterr().err
    assert not out.exists()


def test_expect_total_mismatch_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src, out = tmp_path / "src", tmp_path / "out"
    _fixture(src)
    assert shs.main(["split", "--src", str(src), "--out", str(out), "--expect-total", "12"]) == 1
    assert "12" in capsys.readouterr().err
    assert not out.exists()
