from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_job_or_404, require_verified_profile
from app.core.errors import AppError
from app.db.session import get_db
from app.schemas.job import ScoringWeights
from app.services.activity import log_activity
from app.services.job_parser import parse_job
from app.services.jobs_service import serialize_job
from app.services.matching.service import analyze_all, match_job
from app.services.settings_service import get_scoring_weights, set_scoring_weights

router = APIRouter(prefix="/api/matching", tags=["matching"])


@router.get("/weights")
def read_weights(db: Session = Depends(get_db)) -> dict:
    return {"weights": get_scoring_weights(db)}


@router.put("/weights")
def update_weights(payload: ScoringWeights, db: Session = Depends(get_db)) -> dict:
    weights = set_scoring_weights(db, payload.model_dump())
    log_activity(db, "scoring_weights_updated", "Job-fit scoring weights updated.")
    return {"weights": weights}


@router.post("/jobs/{job_id}")
async def match_single(
    job_id: int, use_ai: bool = True, db: Session = Depends(get_db)
) -> dict:
    _, data = require_verified_profile(db)
    job = get_job_or_404(db, job_id)
    if not job.requirements:
        await parse_job(db, job, use_ai=use_ai)
    result = await match_job(db, job, data, use_ai=use_ai)
    return {"job": serialize_job(job), "fit": result.model_dump()}


@router.post("/analyze-all")
async def analyze_all_jobs(
    use_ai: bool = False, db: Session = Depends(get_db)
) -> dict:
    _, data = require_verified_profile(db)
    try:
        count = await analyze_all(db, use_ai=use_ai)
    except AppError:
        raise
    from app.services.exports.csv_export import export_after_batch
    from app.services.automation.service import run_autopilot

    export_after_batch(db)
    automation = await run_autopilot(db, source="analyze_all")
    return {"analyzed": count, "ai_used": use_ai, "automation": automation}
