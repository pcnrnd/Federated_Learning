"""정제 잡 API"""
from __future__ import annotations

from fastapi import APIRouter, Query

from models.cleaning_schemas import (
    CleaningJob,
    CleaningJobCreate,
    SchemaConsistency,
    CleaningReschedule,
)
from services import cleaning_job_service, cleaning_execution

# 몫 시작·진행·보고는 Flower 회신으로만 받는다(services.flower_cleaning). 사일로용 HTTP 경로는 없다.
router = APIRouter(prefix="/api/cleaning-jobs", tags=["cleaning-jobs"])

@router.get("", response_model=list[CleaningJob])
def list_jobs_endpoint(status: str | None = Query(default=None)) -> list[CleaningJob]:
    return cleaning_job_service.list_jobs(status=status)


@router.post("", response_model=CleaningJob, status_code=201)
def create_job_endpoint(request: CleaningJobCreate) -> CleaningJob:
    return cleaning_job_service.create_job(request)


@router.get("/{job_id}", response_model=CleaningJob)
def get_job_endpoint(job_id: str) -> CleaningJob:
    return cleaning_job_service.get_job(job_id)


@router.get("/{job_id}/schema-consistency", response_model=SchemaConsistency)
def schema_consistency_endpoint(job_id: str) -> SchemaConsistency:
    """사일로 간 공통 스키마 지문 일치 판정"""
    return cleaning_job_service.schema_consistency(job_id)


@router.post("/{job_id}/reschedule", response_model=CleaningJob)
def reschedule_endpoint(job_id: str, request: CleaningReschedule) -> CleaningJob:
    return cleaning_execution.reschedule(job_id, request.scheduled_at)
