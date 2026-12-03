"""배깅 연합 XGBoost 모의 10라운드(X1 첫 완료 지점).

dts 모의 기록(xgb-student-health-20261203)과 같은 원시 CSV·전처리·층화 8:2(시드 42)를 쓰고,
연합 방식만 순환에서 배깅으로 바꾼다: 라운드마다 6곳이 같은 전역 모델에서 동시에 출발해
나무를 더하고, silo_sdk.xgb_bagging으로 새 나무를 silo_id 순서로 이어 붙인다.
새 나무를 그대로 더하므로 사일로 학습률은 설정 eta ÷ 그 라운드 참여 사일로 수다(나무 합이 평균 한 걸음,
pm 판단 12-04). 설정 기록값 eta는 0.3 그대로 둔다.

합격 기준(모두 맞아야 종료 코드 0):
  - 라운드마다 6곳 모두 기여(사일로당 부스팅 2회 = 나무 8개), margin 검산 차 ≤ 1e-6
  - 끝 모델 나무 수 = 라운드 × 6 × 2 × 4(10라운드 480개)
  - 저장한 model.json을 xgboost 3.2.0으로 다시 열어 예측 차 ≤ 1e-6
  - 마지막 라운드 시험 mlogloss가 1라운드보다 낮음
  - 전체 실행이면 최빈 기준이 모의 기록 0.6579와 같음(--sample-per-silo 실행은 형식 확인만, 이 기준은 건너뜀)

실행(backend 폴더에서): python -m scripts.xgb_bagging_sim --csv <원시 CSV> --out <폴더>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from pathlib import Path

LABEL = "체질량지수"
CLASSES = ["정상", "저체중", "과체중", "비만"]
FEATURES = ["학년", "성별", "학교급", "라면", "음료수", "패스트푸드", "육류",
            "우유유제품", "과일", "채소김치제외", "아침식사", "하루수면량"]
SILOS = {
    "silo-1": ["서울"],
    "silo-2": ["경기", "인천"],
    "silo-3": ["강원", "대전", "세종", "충북", "충남"],
    "silo-4": ["광주", "전북", "전남", "제주"],
    "silo-5": ["대구", "경북"],
    "silo-6": ["부산", "울산", "경남"],
}
SEED = 42
TREES_PER_SILO = 2
PARAMS = {"objective": "multi:softprob", "num_class": 4, "max_depth": 4,
          "eta": 0.3, "nthread": 4, "seed": SEED}
TOLERANCE = 1e-6
EXPECTED_BASELINE = 0.6579  # 모의 기록 REPORT.md:9-18
XGBOOST_VERSION = "3.2.0"


def load_silos(csv_path: Path, sample_per_silo: int | None) -> dict:
    """사일로별 학습·시험 DMatrix. 모의 기록 Silo 클래스와 같은 전처리·분할."""
    import pandas as pd
    import xgboost as xgb
    from sklearn.model_selection import train_test_split

    raw = pd.read_csv(csv_path, encoding="utf-8-sig", low_memory=False)
    silos = {}
    for silo_id, regions in SILOS.items():
        sub = raw[raw["시도"].isin(regions)][FEATURES + [LABEL]].dropna()
        if sample_per_silo:
            sub = sub.head(sample_per_silo)
        x = sub[FEATURES].assign(
            성별=sub["성별"].map({"남": 0, "여": 1}),
            학교급=sub["학교급"].map({"초": 0, "중": 1, "고": 2})).astype(float)
        y = sub[LABEL].map({c: i for i, c in enumerate(CLASSES)}).astype(int)
        xtr, xte, ytr, yte = train_test_split(x, y, test_size=0.2, stratify=y, random_state=SEED)
        # 열 이름 없이 넘긴다: 나무 0개 시작 모델에 특성 이름이 없어 이름이 섞이면 예측이 거부된다
        silos[silo_id] = {"train": xgb.DMatrix(xtr.to_numpy(), label=ytr.to_numpy()), "test_x": xte.to_numpy(),
                          "test_y": yte.to_numpy(), "n_train": len(ytr), "n_test": len(yte)}
    return silos


def silo_params(participants: int) -> dict:
    """사일로 학습 설정: 학습률만 참여 사일로 수로 나눈다."""
    return {**PARAMS, "eta": PARAMS["eta"] / participants}


def local_update(model: bytes, dtrain, participants: int) -> bytes:
    """사일로: 전역 모델에서 출발해 나무를 더하고 모델 전체를 돌려준다."""
    import xgboost as xgb

    start = xgb.Booster()
    start.load_model(bytearray(model))
    return bytes(xgb.train(silo_params(participants), dtrain, num_boost_round=TREES_PER_SILO, xgb_model=start).save_raw("json"))


def evaluate(model: bytes, test_x, test_y) -> dict:
    import numpy as np
    import xgboost as xgb
    from sklearn.metrics import balanced_accuracy_score

    booster = xgb.Booster()
    booster.load_model(bytearray(model))
    prob = booster.predict(xgb.DMatrix(test_x))
    pred = prob.argmax(1)
    picked = np.clip(prob[np.arange(len(test_y)), test_y], 1e-15, 1.0)
    return {"acc": float(np.mean(pred == test_y)),
            "balanced_acc": float(balanced_accuracy_score(test_y, pred)),
            "mlogloss": float(-np.mean(np.log(picked)))}


def run_rounds(silos: dict, rounds: int, test_x, test_y) -> tuple[bytes, list[dict]]:
    from silo_sdk import xgb_bagging

    model = xgb_bagging.start_model(PARAMS, num_feature=len(FEATURES))
    history = []
    for rnd in range(1, rounds + 1):
        before = xgb_bagging.tree_count(model)
        updates = [(silo_id, local_update(model, silo["train"], len(silos))) for silo_id, silo in silos.items()]
        added = {silo_id: xgb_bagging.tree_count(raw) - before for silo_id, raw in updates}
        merged = xgb_bagging.append_silo_trees(model, updates)
        gap = xgb_bagging.margin_gap(model, updates, merged, test_x)
        model = merged
        row = {"round": rnd, "trees": xgb_bagging.tree_count(model), "margin_gap": gap,
               "silo_eta": silo_params(len(silos))["eta"],
               "contributors": sum(1 for n in added.values() if n == TREES_PER_SILO * PARAMS["num_class"]),
               **evaluate(model, test_x, test_y)}
        history.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return model, history


def reopen_gap(model_path: Path, model: bytes, test_x) -> float:
    import numpy as np
    import xgboost as xgb

    if xgb.__version__ != XGBOOST_VERSION:
        raise RuntimeError(f"xgboost {XGBOOST_VERSION}이 필요합니다(현재 {xgb.__version__})")
    first, reopened = xgb.Booster(), xgb.Booster()
    first.load_model(bytearray(model))
    reopened.load_model(str(model_path))
    dtest = xgb.DMatrix(test_x)
    return float(np.max(np.abs(first.predict(dtest) - reopened.predict(dtest))))


def judge(history: list[dict], trees: int, reopen: float, baseline: float, rounds: int,
          full_run: bool) -> dict:
    silos, per_silo = len(SILOS), TREES_PER_SILO * PARAMS["num_class"]
    checks = {
        "all_silos_every_round": all(r["contributors"] == silos for r in history) and len(history) == rounds,
        "margin_gap_le_1e-6": all(r["margin_gap"] <= TOLERANCE for r in history),
        "tree_count": trees == rounds * silos * per_silo,
        "reopen_gap_le_1e-6": reopen <= TOLERANCE,
        "mlogloss_last_lt_first": len(history) > 1 and history[-1]["mlogloss"] < history[0]["mlogloss"],
    }
    if full_run:
        checks["baseline_matches_0.6579"] = round(baseline, 4) == EXPECTED_BASELINE
    return checks


def write_outputs(out: Path, model: bytes, history: list[dict]) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    model_path = out / "model.json"
    model_path.write_bytes(model)
    with (out / "metrics.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(history[0]))
        writer.writeheader()
        writer.writerows(history)
    return model_path


def main(argv: list[str] | None = None) -> int:
    import numpy as np
    import xgboost as xgb

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--sample-per-silo", type=int, default=None, help="사일로마다 앞 N행만(형식 확인용)")
    args = ap.parse_args(argv)
    started = time.time()
    silos = load_silos(args.csv, args.sample_per_silo)
    test_x = np.vstack([s["test_x"] for s in silos.values()])
    test_y = np.concatenate([s["test_y"] for s in silos.values()])
    counts = np.bincount(test_y, minlength=len(CLASSES))
    baseline = float(counts.max() / counts.sum())
    model, history = run_rounds(silos, args.rounds, test_x, test_y)
    model_path = write_outputs(args.out, model, history)
    reopen = reopen_gap(model_path, model, test_x)
    from silo_sdk import xgb_bagging

    trees = xgb_bagging.tree_count(model)
    checks = judge(history, trees, reopen, baseline, args.rounds, args.sample_per_silo is None)
    summary = {
        "passed": all(checks.values()), "checks": checks, "trees": trees, "reopen_gap": reopen,
        "baseline_majority_acc": round(baseline, 4), "baseline_class": CLASSES[int(counts.argmax())],
        "test_rows": int(counts.sum()), "xgboost": xgb.__version__,
        "csv_sha256": hashlib.sha256(args.csv.read_bytes()).hexdigest(),
        "model_sha256": hashlib.sha256(model).hexdigest(), "sample_per_silo": args.sample_per_silo,
        "silos": {k: {"train": v["n_train"], "test": v["n_test"]} for k, v in silos.items()},
        "elapsed_sec": round(time.time() - started, 1),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
