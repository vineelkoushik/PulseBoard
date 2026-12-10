from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, HttpUrl

class AlertChannelCreate(BaseModel):
    channel_type: Literal["webhook"] = "webhook"
    target_url: HttpUrl

class AlertChannelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    channel_type: str
    created_at: datetime

class AlertChannelList(BaseModel):
    channels: list[AlertChannelResponse]