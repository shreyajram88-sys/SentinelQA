"""FastAPI application factory and lightweight liveness endpoint."""

from fastapi import FastAPI

from sentinelqa.api.routes import router
from sentinelqa.core.constants import APP_NAME

app = FastAPI(title=APP_NAME, version="0.1.0")
app.include_router(router)
