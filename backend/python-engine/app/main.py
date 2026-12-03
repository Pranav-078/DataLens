from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.logging_config import configure_logging, logger
from app.config import settings
from app.api import health, profile_stub, profile_tables, profile_images

configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info(f"datasage-profiler listening on port {settings.PROFILER_PORT}")
    yield


app = FastAPI(title="DataSage Profiler", version="0.2.0", lifespan=lifespan)

app.include_router(health.router)
# profile_stub.py retains the legacy "/internal/profile" contract.
app.include_router(profile_stub.router, tags=["internal"])
# The CSV profiler remains stateless; Node owns database persistence.
app.include_router(profile_tables.router, tags=["internal"])
# Private image-analysis routes are called only by the authenticated Node API.
app.include_router(profile_images.router, tags=["internal"])
