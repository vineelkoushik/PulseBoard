from fastapi import FastAPI
from app.routers.auth import router as auth_router
from app.routers.monitors import router as monitors_router
from app.routers.workspace import router as workspace_router
from app.routers.incidents import router as incidents_router
from app.routers.alert_channels import router as alert_channels_router
from app.routers.public_status import router as public_status_router

app = FastAPI(title="PulseBoard")

app.include_router(auth_router)
app.include_router(monitors_router)
app.include_router(workspace_router)
app.include_router(incidents_router)
app.include_router(alert_channels_router)
app.include_router(public_status_router)


@app.get("/health")
def health_check():
    return {"status": "ok"}