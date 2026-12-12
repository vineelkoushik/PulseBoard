from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from app.config import settings
from app.routers.auth import router as auth_router
from app.routers.monitors import router as monitors_router
from app.routers.workspace import router as workspace_router
from app.routers.incidents import router as incidents_router
from app.routers.alert_channels import router as alert_channels_router
from app.routers.public_status import router as public_status_router

app = FastAPI(title="PulseBoard")

Instrumentator().instrument(app).expose(
    app,
    endpoint="/metrics",
    include_in_schema=False,
)

allowed_origins = [
    origin.strip()
    for origin in settings.CORS_ORIGINS.split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=[
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    ],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Workspace-ID",
    ],
)

@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = (
        "strict-origin-when-cross-origin"
    )
    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=()"
    )
    return response

app.include_router(auth_router)
app.include_router(monitors_router)
app.include_router(workspace_router)
app.include_router(incidents_router)
app.include_router(alert_channels_router)
app.include_router(public_status_router)

@app.get("/health")
def health_check():
    return {"status": "ok"}
