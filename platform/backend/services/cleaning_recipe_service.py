"""정제 레시피 서비스 — SemVer 기반 등록/조회와 규칙 지문(recipe_hash)

무결성(계획 R1):
  * 등록 때 사일로 SDK와 같은 정규 JSON sha256으로 recipe_hash를 만들어 저장한다.
    지문 대상은 단일 조회(GET /{name}/{version}) 본문 그대로다 — 사일로가 그 본문으로 다시 계산한다.
  * 작업은 생성 때 그 지문을 고정한다(pinned_hash). 저장 내용이 바뀌었으면 작업을 만들지 않는다.
  * 작업이 참조하는 레시피는 지울 수 없고, 지운 이름@버전은 내용을 남겨 두어 다시 등록할 수 없다.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from config.cleaning_manager import load_recipes, save_recipes
from models.cleaning_schemas import CleaningRecipe, CleaningRecipeRequest, RegisteredRecipe
from services.cleaning_recipes import validate_mapping_usage, validate_step_params

logger = logging.getLogger(__name__)

# 저장 항목 중 지문 대상이 아닌 칸 (조회 본문에도 싣지 않는다)
_META_FIELDS = ("recipe_hash", "deleted_at")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _semver_tuple(version: str) -> tuple[int, int, int]:
    a, b, c = version.split(".")
    return int(a), int(b), int(c)


def recipe_hash(recipe: CleaningRecipe) -> str:
    """silo_sdk.cleaning.recipe_hash와 같은 정규 JSON sha256 (중앙은 silo_sdk를 import하지 않는다)"""
    content = recipe.model_dump(mode="json", exclude=set(_META_FIELDS))
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _live(payload: Any) -> bool:
    return isinstance(payload, dict) and not payload.get("deleted_at")


def _registered(name: str, version: str, payload: dict[str, Any]) -> RegisteredRecipe:
    recipe = CleaningRecipe(name=name, version=version, **payload)
    return RegisteredRecipe(**recipe.model_dump(), recipe_hash=payload.get("recipe_hash")
                            or recipe_hash(recipe))


def list_recipes() -> list[RegisteredRecipe]:
    raw = load_recipes()
    out: list[RegisteredRecipe] = []
    for name, versions in raw.items():
        if not isinstance(versions, dict):
            continue
        for version, payload in versions.items():
            if _live(payload):
                out.append(_registered(name, version, payload))
    out.sort(key=lambda r: (r.name, _semver_tuple(r.version)))
    return out


def _payload(name: str, version: str) -> dict[str, Any]:
    payload = load_recipes().get(name, {}).get(version)
    if not _live(payload):
        raise HTTPException(status_code=404, detail=f"레시피 '{name}@{version}' 없음")
    return payload


def get_recipe(name: str, version: str) -> CleaningRecipe:
    return CleaningRecipe(name=name, version=version, **_payload(name, version))


def pinned_hash(name: str, version: str) -> str:
    """작업이 고정할 지문 — 저장된 지문과 지금 내용의 지문이 다르면 거부한다"""
    payload = _payload(name, version)
    actual = recipe_hash(CleaningRecipe(name=name, version=version, **payload))
    stored = payload.get("recipe_hash")
    if stored and stored != actual:
        raise HTTPException(status_code=409,
                            detail=f"레시피 '{name}@{version}' 내용이 등록 때와 다릅니다")
    return actual


def register_recipe(request: CleaningRecipeRequest) -> CleaningRecipe:
    """등록 본문을 돌려준다(지문 대상 그대로). 지문은 recipe_hash(본문)·API 응답에 있다"""
    # step 파라미터·허용값·매핑표 참조 사전 검증
    source_formats = (
        {name: src.format for name, src in request.mapping.sources.items()}
        if request.mapping
        else None
    )
    for step in request.steps:
        try:
            validate_step_params(step.type, step.params)
            validate_mapping_usage(step.type, step.params, source_formats)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    raw = load_recipes()
    versions = raw.setdefault(request.name, {})
    if request.version in versions:
        deleted = not _live(versions[request.version])
        raise HTTPException(
            status_code=409,
            detail=f"'{request.name}@{request.version}'은 "
            + ("지운 버전이라 다시 쓸 수 없음 — 새 버전으로 등록" if deleted else "이미 등록됨"),
        )
    recipe = CleaningRecipe(
        name=request.name,
        version=request.version,
        description=request.description,
        steps=request.steps,
        created_at=_now_iso(),
        mapping=request.mapping,
    )
    digest = recipe_hash(recipe)
    payload = recipe.model_dump()
    payload.pop("name")
    payload.pop("version")
    versions[request.version] = {**payload, "recipe_hash": digest}
    save_recipes(raw)
    logger.info("레시피 등록: %s@%s (steps=%d, hash=%s)",
                request.name, request.version, len(request.steps), digest[:12])
    return recipe


def delete_recipe(name: str, version: str) -> None:
    """작업이 참조하면 409. 지운 버전은 내용을 남기고 deleted_at만 적는다(이름@버전 재사용 금지)"""
    from services import cleaning_job_service  # 순환 import 회피 (작업 서비스가 이 모듈을 쓴다)

    with cleaning_job_service._lock:  # 작업 생성과 겹쳐 참조 확인이 빗나가지 않게
        raw = load_recipes()
        if not _live(raw.get(name, {}).get(version)):
            raise HTTPException(status_code=404, detail=f"레시피 '{name}@{version}' 없음")
        users = sorted(
            job.job_id for job in cleaning_job_service.list_jobs()
            if (job.recipe_name, job.recipe_version) == (name, version)
        )
        if users:
            raise HTTPException(
                status_code=409,
                detail=f"레시피 '{name}@{version}'은 작업 {users}이 참조 중이라 지울 수 없음",
            )
        raw[name][version] = {**raw[name][version], "deleted_at": _now_iso()}
        save_recipes(raw)


def list_versions(name: str) -> list[RegisteredRecipe]:
    versions = load_recipes().get(name)
    items = [
        _registered(name, v, p) for v, p in (versions or {}).items() if _live(p)
    ] if isinstance(versions, dict) else []
    if not items:
        raise HTTPException(status_code=404, detail=f"레시피 '{name}' 없음")
    items.sort(key=lambda r: _semver_tuple(r.version), reverse=True)
    return items
