"""정제 레시피 API"""
from __future__ import annotations

from fastapi import APIRouter

from models.cleaning_schemas import (
    CleaningRecipe,
    CleaningRecipeRequest,
    DryRunRequest,
    DryRunResult,
    RegisteredRecipe,
    StepCatalogEntry,
)
from services import cleaning_recipe_service, flower_cleaning
from services.cleaning_recipes import step_catalog

router = APIRouter(prefix="/api/cleaning-recipes", tags=["cleaning-recipes"])


@router.get("/steps", response_model=list[StepCatalogEntry])
def list_steps_endpoint() -> list[StepCatalogEntry]:
    """정제 단계 14종 설명표 — 덱 7쪽 순서(통합 6종 → 기본 정제 8종)"""
    return step_catalog()


@router.get("", response_model=list[RegisteredRecipe])
def list_recipes_endpoint() -> list[RegisteredRecipe]:
    return cleaning_recipe_service.list_recipes()


@router.post("", response_model=RegisteredRecipe, status_code=201)
def register_recipe_endpoint(request: CleaningRecipeRequest) -> RegisteredRecipe:
    recipe = cleaning_recipe_service.register_recipe(request)
    return RegisteredRecipe(**recipe.model_dump(),
                            recipe_hash=cleaning_recipe_service.recipe_hash(recipe))


@router.get("/{name}/versions", response_model=list[RegisteredRecipe])
def list_versions_endpoint(name: str) -> list[RegisteredRecipe]:
    return cleaning_recipe_service.list_versions(name)


@router.get("/{name}/{version}", response_model=CleaningRecipe)
def get_recipe_endpoint(name: str, version: str) -> CleaningRecipe:
    return cleaning_recipe_service.get_recipe(name, version)


@router.delete("/{name}/{version}")
def delete_recipe_endpoint(name: str, version: str) -> dict[str, bool]:
    cleaning_recipe_service.delete_recipe(name, version)
    return {"ok": True}


@router.post("/{name}/{version}/dry-runs", response_model=DryRunResult, status_code=202)
def submit_dry_run_endpoint(name: str, version: str, request: DryRunRequest) -> DryRunResult:
    """시험 실행 — 사일로가 저장·HDFS 없이 단계별 건수만 센다(1~9건은 가림)"""
    dry_run_id = flower_cleaning.submit_dry_run(name, version, request.group_id, request.dataset_label)
    return DryRunResult(dry_run_id=dry_run_id, status="running")


@router.get("/{name}/{version}/dry-runs/{dry_run_id}", response_model=DryRunResult)
def get_dry_run_endpoint(name: str, version: str, dry_run_id: str) -> DryRunResult:
    return DryRunResult(**flower_cleaning.dry_run_result(name, version, dry_run_id))
