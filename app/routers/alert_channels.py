
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import get_db
from app.deps import get_current_membership, get_current_workspace, require_admin
from app.models.alert_channel import AlertChannel
from app.models.membership import Membership
from app.models.workspace import Workspace
from app.schemas.alert_channel import AlertChannelCreate, AlertChannelResponse, AlertChannelList
from app.services.url_security import UnsafeURLError, validate_webhook_url

router = APIRouter(prefix="/alert-channels", tags=["Alert Channels"])


def get_alert_channel(
    channel_id: int,
    workspace_id: int,
    db: Session,
) -> AlertChannel:
    channel = db.scalar(
        select(AlertChannel).where(
            AlertChannel.id == channel_id,
            AlertChannel.workspace_id == workspace_id,
        )
    )
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert channel not found",
        )
    return channel


@router.post(
    "",
    response_model=AlertChannelResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_alert_channel(
    data: AlertChannelCreate,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    try:
        validate_webhook_url(str(data.target_url))
    except UnsafeURLError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    channel = AlertChannel(
        workspace_id=workspace.id,
        channel_type=data.channel_type,
        target_url=str(data.target_url),
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return channel


@router.get("", response_model=AlertChannelList)
def list_alert_channels(
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    channels = db.scalars(
        select(AlertChannel)
        .where(AlertChannel.workspace_id == workspace.id)
        .order_by(AlertChannel.id.desc())
    ).all()

    return AlertChannelList(channels=channels)


@router.delete(
    "/{channel_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_alert_channel(
    channel_id: int,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    channel = get_alert_channel(channel_id, workspace.id, db)
    db.delete(channel)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
