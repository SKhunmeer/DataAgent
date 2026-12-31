from fastapi import APIRouter

from app.api.v1 import auth, incidents, jobs, knowledge, pipelines

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(pipelines.router)
api_router.include_router(incidents.router)
api_router.include_router(jobs.router)
api_router.include_router(knowledge.router)
