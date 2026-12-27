"""Explicit start/run/read protocol for research; polling never starts AI."""
from uuid import UUID
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_member, get_current_membership
from app.database import get_db
from app.models.user import User
from app.schemas.chat import ChatResponse, ResearchJobStart, ResearchJobResponse
from app.services.research_jobs import start_job, run_job, load_job, list_jobs, job_status

router = APIRouter(prefix="/research", tags=["chat"])


@router.post("", response_model=ResearchJobResponse)
async def start_research(data: ResearchJobStart, org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member)):
    row = await start_job(db,organization_id=org_id,user_id=current_user.id,**data.model_dump())
    return job_status(row)


@router.get("", response_model=list[ResearchJobResponse])
async def list_research(org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership)):
    rows = await list_jobs(db,organization_id=org_id,user_id=current_user.id)
    return [job_status(row) for row in rows]


@router.get("/{job_id}", response_model=ResearchJobResponse)
async def get_research(job_id: UUID, org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _membership=Depends(get_current_membership)):
    return job_status(await load_job(db,job_id=job_id,organization_id=org_id,user_id=current_user.id))


@router.post("/{job_id}/run", response_model=ChatResponse)
async def run_research(job_id: UUID, org_id: UUID = Query(...),
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
    _membership=Depends(require_member)):
    return await run_job(db,job_id=job_id,organization_id=org_id,user_id=current_user.id)
