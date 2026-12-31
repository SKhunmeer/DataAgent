"""Tenant-safe job status contract for asynchronous API workflows."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.models.audit import Job

JobStatus = Literal["queued", "running", "succeeded", "failed"]


class JobOut(BaseModel):
    id: UUID
    job_type: str
    status: JobStatus
    incident_id: UUID | None = None
    attempts: int
    max_attempts: int
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime
    run_after: datetime

    @classmethod
    def from_model(cls, job: Job) -> "JobOut":
        incident_id: UUID | None = None
        if isinstance(job.payload, dict):
            raw_incident_id = job.payload.get("incident_id")
            if raw_incident_id:
                try:
                    incident_id = UUID(str(raw_incident_id))
                except (ValueError, TypeError, AttributeError):
                    incident_id = None
        return cls(
            id=job.id,
            job_type=job.job_type,
            status=job.status,
            incident_id=incident_id,
            attempts=job.attempts,
            max_attempts=job.max_attempts,
            last_error=job.last_error,
            created_at=job.created_at,
            updated_at=job.updated_at,
            run_after=job.run_after,
        )
