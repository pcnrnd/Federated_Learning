"""학생건강 정제 실측(C3): PC 사전 실행값, 사일로 출력 대조, 전달 경로(flower·rest) 비교.

  prerun  : C1로 나눈 사일로 폴더마다 규칙을 실행기와 같은 코드로 돌려 기대값(행 수·단계별 건수·output_hash)을 만든다.
  measure : 실제 정제 뒤 사일로 데이터 폴더의 `.cleaned/<output_id>/`를 읽어 기대값·hdfs_readback과 대조한다.
            --transport로 어느 전달 경로의 결과인지 적는다.
  compare : flower·rest 두 measure 결과의 사일로별 output_hash·rows_out·단계별 건수가 같은지 본다.

실행(backend 폴더에서): python -m scripts.measure_cleaning <하위 명령> ...
measure·compare는 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

SILOS = [f"silo-{n}" for n in range(1, 7)]
COMPARED = ("output_hash", "rows_in", "rows_out", "step_counters")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def prerun(split: Path, recipe_path: Path, partitions: int, parallelism: int) -> dict:
    from silo_sdk.cleaning import apply_recipe
    from silo_sdk.cleaning_output import digest, encoded, source_paths
    from silo_sdk.integration import load_sources

    recipe = _read_json(recipe_path)
    silos = {}
    for silo in SILOS:
        tables = load_sources(source_paths(str(split / silo), {}, recipe))
        cleaned, counters = apply_recipe(tables, recipe["steps"], mapping=recipe["mapping"],
                                         partitions=partitions, parallelism=parallelism)
        silos[silo] = {"rows_in": sum(len(rows) for rows in tables.values()), "rows_out": len(cleaned),
                       "step_counters": counters, "output_hash": digest(encoded(cleaned))}
    return {"recipe": f"{recipe['name']}@{recipe['version']}", "silos": silos,
            "rows_in_total": sum(s["rows_in"] for s in silos.values()),
            "rows_out_total": sum(s["rows_out"] for s in silos.values())}


def find_manifest(data_dir: Path, job_id: str | None) -> Path:
    found = []
    for path in sorted((data_dir / ".cleaned").glob("*/manifest.json")):
        if job_id is None or _read_json(path).get("job_id") == job_id:
            found.append(path)
    if len(found) != 1:
        raise ValueError(f"{data_dir}: 정제 manifest가 {len(found)}개입니다(--job-id로 하나를 고르세요)")
    return found[0]


def measure_silo(data_dir: Path, job_id: str | None, expected: dict, require_hdfs: bool) -> dict:
    manifest_path = find_manifest(data_dir, job_id)
    manifest = _read_json(manifest_path)
    rows_hash = _sha((manifest_path.parent / "rows.json").read_bytes())
    readback_path = manifest_path.parent / "hdfs_readback.json"
    readback = _read_json(readback_path) if readback_path.is_file() else None
    checks = {
        "rows_json_hash": rows_hash == manifest["output_hash"],
        "hdfs_readback": (readback is not None and readback["sha256"] == manifest["output_hash"])
        if require_hdfs else readback is None or readback["sha256"] == manifest["output_hash"],
        **{f"expected_{field}": manifest.get(field) == expected.get(field) for field in COMPARED},
    }
    picked = {field: manifest.get(field) for field in (*COMPARED, "recipe_hash", "schema_fingerprint",
                                                       "output_id", "job_id")}
    return {**picked, "hdfs_sha256": readback and readback["sha256"], "checks": checks}


def measure(data_root: Path, transport: str, expected: dict, job_id: str | None, require_hdfs: bool) -> dict:
    silos = {silo: measure_silo(data_root / silo, job_id, expected["silos"][silo], require_hdfs)
             for silo in SILOS}
    checks = {
        "silos_pass": all(all(s["checks"].values()) for s in silos.values()),
        "recipe_hash_same": len({s["recipe_hash"] for s in silos.values()}) == 1,
        "consistent_schema": len({s["schema_fingerprint"] for s in silos.values()}) == 1,
        "rows_in_total": sum(s["rows_in"] for s in silos.values()) == expected["rows_in_total"],
    }
    return {"transport": transport, "passed": all(checks.values()), "checks": checks, "silos": silos}


def compare(first: dict, second: dict) -> dict:
    diffs = [{"silo": silo, "field": field, first["transport"]: first["silos"][silo][field],
              second["transport"]: second["silos"][silo][field]}
             for silo in SILOS for field in COMPARED
             if first["silos"][silo][field] != second["silos"][silo][field]]
    return {"same": not diffs, "transports": [first["transport"], second["transport"]], "differences": diffs}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prerun")
    p.add_argument("--split", type=Path, required=True, help="C1 출력 폴더(silo-N/ 아래 원천 5개)")
    p.add_argument("--recipe", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--partitions", type=int, default=4)
    p.add_argument("--parallelism", type=int, default=2)
    m = sub.add_parser("measure")
    m.add_argument("--data-root", type=Path, required=True, help="silo-N/ 아래가 사일로 데이터 폴더")
    m.add_argument("--transport", choices=["flower", "rest"], required=True)
    m.add_argument("--expected", type=Path, required=True, help="prerun 결과")
    m.add_argument("--out", type=Path, required=True)
    m.add_argument("--job-id")
    m.add_argument("--require-hdfs", action="store_true", help="hdfs_readback.json이 없으면 실패")
    c = sub.add_parser("compare")
    c.add_argument("first", type=Path)
    c.add_argument("second", type=Path)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "prerun":
        result = prerun(args.split, args.recipe, args.partitions, args.parallelism)
        ok = True
    elif args.command == "measure":
        try:
            result = measure(args.data_root, args.transport, _read_json(args.expected), args.job_id,
                             args.require_hdfs)
        except (OSError, ValueError, KeyError) as exc:
            print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False))
            return 1
        ok = result["passed"]
    else:
        result = compare(_read_json(args.first), _read_json(args.second))
        ok = result["same"]
    if args.command != "compare":
        _write_json(args.out, result)
    print(json.dumps(result if args.command == "compare" else {k: v for k, v in result.items() if k != "silos"},
                     ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
