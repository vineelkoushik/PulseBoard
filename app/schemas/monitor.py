from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
class MonitorCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    url: HttpUrl
    method: str = Field(default="GET", pattern="^(GET|HEAD)$")
    interval_seconds: int = Field(default=60, ge=30, le=3600)
    timeout_seconds: int = Field(default=10, ge=1, le=30)
    expected_status: int = Field(default=200, ge=100, le=599)
    is_public: bool = False
class MonitorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    url: HttpUrl | None = None
    method: str | None = Field(default=None, pattern="^(GET|HEAD)$")
    interval_seconds: int | None = Field(default=None, ge=30, le=3600)
    timeout_seconds: int | None = Field(default=None, ge=1, le=30)
    expected_status: int | None = Field(default=None, ge=100, le=599)
    is_active: bool | None = None
    is_public: bool | None = None
class MonitorResponse(BaseModel):
    id: int
    workspace_id: int
    name: str
    url: str
    method: str
    interval_seconds: int
    timeout_seconds: int
    expected_status: int
    is_active: bool
    is_public: bool
    next_check_at: datetime | None
    consecutive_failures: int
    state: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)