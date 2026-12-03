"""xgboost-cpu 3.2.0이 Flower 이미지·FAB·백엔드 세 곳에 같게 고정됐는지(X2)."""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def test_xgboost_pinned_in_image_fab_and_backend():
    for path in (BACKEND.parent / "flower" / "Dockerfile", BACKEND / "flower_app" / "pyproject.toml",
                 BACKEND / "requirements.txt"):
        specs = re.findall(r"xgboost[\w-]*\s*[=<>~!]=?\s*[\w.]+", path.read_text(encoding="utf-8"))
        assert specs == ["xgboost-cpu==3.2.0"], (path, specs)
