"""정제 레시피 API"""
from __future__ import annotations

from fastapi import APIRouter

from models.cleaning_schemas import (
    CleaningRecipe,
    CleaningRecipeRequest,
    RegisteredRecipe,
    StepCatalogEntry,
)
from services import cleaning_recipe_service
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
