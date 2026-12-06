from fastapi import FastAPI
from app.routers.auth import router as auth_router
from app.routers.monitors import router as monitors_router
from app.routers.workspace import router as workspace_router
app = FastAPI(title="PulseBoard")
app.include_router(auth_router)
app.include_router(monitors_router)
app.include_router(workspace_router)
@app.get("/health")
def health_check():
    return {"status": "ok"}
