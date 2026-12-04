"""학생건강(HVC) 원천 5개 CSV를 시도 기준 6개 지역 사일로로 나누고 sha256 매니페스트를 남긴다.

신체발달 3개 표는 시도로, 설문·혈압기록은 학생키를 신체발달 표에서 찾아 사일로를 정한다.
split은 사일로마다 5개 파일과 manifest.json을 쓰고, verify는 복사된 파일의 해시·행 수를
매니페스트와 다시 대조한다(표준 라이브러리만 사용).

사용 예:
    python scripts/split_student_health.py split --src SRC --out OUT --expect-total 247009
    python scripts/split_student_health.py verify --out OUT
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

DATASET = "student-health-hvc"
ENCODING = "utf-8-sig"
BODY_SOURCES = {
    "body_elementary": "수평_초등_신체발달.csv",
    "body_middle": "수평_중등_신체발달.csv",
    "body_high": "수평_고등_신체발달.csv",
}
KEYED_SOURCES = {
    "survey": "수직_건강조사설문_라면수면응답.csv",
    "bp_records": "교차_건강검진_혈압기록.csv",
}
SOURCES = {**BODY_SOURCES, **KEYED_SOURCES}
SILOS = {
    "silo-1": ["서울"],
    "silo-2": ["경기", "인천"],
    "silo-3": ["강원", "대전", "세종", "충북", "충남"],
    "silo-4": ["광주", "전북", "전남", "제주"],
    "silo-5": ["대구", "경북"],
    "silo-6": ["부산", "울산", "경남"],
}
REGION_TO_SILO = {region: silo for silo, regions in SILOS.items() for region in regions}
KEY_COL = "학생키"
REGION_COL = "시도"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open(encoding=ENCODING, newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        return header, list(reader)


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding=ENCODING, newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def count_rows(path: Path) -> int:
    return len(read_csv(path)[1])


def load_sources(src: Path) -> dict[str, tuple[list[str], list[list[str]]]]:
    return {name: read_csv(src / filename) for name, filename in SOURCES.items()}


def partition(
    tables: dict[str, tuple[list[str], list[list[str]]]],
) -> tuple[dict[str, dict[str, list[list[str]]]], list[str]]:
    """원천별 행을 사일로별로 나눈다. 반환: (silo -> source -> rows, 오류 메시지 목록)."""
    split: dict[str, dict[str, list[list[str]]]] = {s: {n: [] for n in SOURCES} for s in SILOS}
    errors: list[str] = []
    key_to_silo: dict[str, str] = {}
    for name in BODY_SOURCES:
        header, rows = tables[name]
        key_i, region_i = header.index(KEY_COL), header.index(REGION_COL)
        unknown = 0
        for row in rows:
            silo = REGION_TO_SILO.get(row[region_i])
            if silo is None:
                unknown += 1
                continue
            key_to_silo[row[key_i]] = silo
            split[silo][name].append(row)
        if unknown:
            errors.append(f"{name}: SILOS에 없는 시도 {unknown}행")
    for name in KEYED_SOURCES:
        header, rows = tables[name]
        key_i = header.index(KEY_COL)
        unmatched = 0
        for row in rows:
            silo = key_to_silo.get(row[key_i])
            if silo is None:
                unmatched += 1
                continue
            split[silo][name].append(row)
        if unmatched:
            errors.append(f"{name}: 신체발달 표에 없는 학생키 {unmatched}행")
    return split, errors


def silo_row_summary(files: dict[str, list[list[str]]]) -> dict[str, int]:
    body = sum(len(files[n]) for n in BODY_SOURCES)
    survey, bp = len(files["survey"]), len(files["bp_records"])
    return {"body": body, "survey": survey, "bp_records": bp, "total": body + survey + bp}


def write_silos(
    out: Path,
    tables: dict[str, tuple[list[str], list[list[str]]]],
    split: dict[str, dict[str, list[list[str]]]],
) -> dict[str, dict]:
    silos: dict[str, dict] = {}
    for silo, files in split.items():
        entries = {}
        for name, rows in files.items():
            rel = f"{silo}/{name}.csv"
            write_csv(out / rel, tables[name][0], rows)
            entries[name] = {"path": rel, "rows": len(rows), "sha256": sha256_file(out / rel)}
        silos[silo] = {"regions": SILOS[silo], "files": entries, "rows": silo_row_summary(files)}
    return silos


def run_split(src: Path, out: Path, expect_total: int | None) -> int:
    tables = load_sources(src)
    split, errors = partition(tables)
    total = sum(silo_row_summary(files)["total"] for files in split.values())
    if expect_total is not None and total != expect_total:
        errors.append(f"총 행 수 {total} != 기대값 {expect_total}")
    if errors:
        print("분할 중단: " + "; ".join(errors), file=sys.stderr)
        return 1
    manifest = {
        "dataset": DATASET,
        "sources": {
            name: {
                "original": filename,
                "sha256": sha256_file(src / filename),
                "rows": len(tables[name][1]),
            }
            for name, filename in SOURCES.items()
        },
        "silos": write_silos(out, tables, split),
        "rows_total": total,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    summary = {silo: info["rows"] for silo, info in manifest["silos"].items()}
    print(json.dumps({"silos": summary, "rows_total": total}, ensure_ascii=False))
    return 0


def check_file(out: Path, entry: dict) -> list[dict]:
    path = out / entry["path"]
    if not path.is_file():
        return [{"path": entry["path"], "field": "exists", "expected": True, "actual": False}]
    actual = {"sha256": sha256_file(path), "rows": count_rows(path)}
    return [
        {"path": entry["path"], "field": field, "expected": entry[field], "actual": value}
        for field, value in actual.items()
        if entry[field] != value
    ]


def run_verify(out: Path) -> int:
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    mismatches = [
        problem
        for info in manifest["silos"].values()
        for entry in info["files"].values()
        for problem in check_file(out, entry)
    ]
    print(json.dumps({"ok": not mismatches, "mismatches": mismatches}, ensure_ascii=False))
    return 0 if not mismatches else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_split = sub.add_parser("split", help="원천 5개 CSV를 사일로별로 나누고 매니페스트 작성")
    p_split.add_argument("--src", type=Path, required=True)
    p_split.add_argument("--out", type=Path, required=True)
    p_split.add_argument("--expect-total", type=int, default=None)
    p_verify = sub.add_parser("verify", help="매니페스트의 sha256·행 수 재확인")
    p_verify.add_argument("--out", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "split":
        return run_split(args.src, args.out, args.expect_total)
    return run_verify(args.out)


if __name__ == "__main__":
    sys.exit(main())
