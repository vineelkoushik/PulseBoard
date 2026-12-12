
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.database import get_db
from app.deps import require_admin, get_current_workspace
from app.models.membership import Membership
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.workspace import (
    MemberCreate,
    MemberResponse,
    WorkspacePlanUpdate,
    WorkspacePlanResponse,
)

router = APIRouter(prefix="/workspace", tags=["Workspace"])


@router.post(
    "/members",
    response_model=MemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_workspace_member(
    data: MemberCreate,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(User.email == data.email)
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    existing_membership = db.scalar(
        select(Membership).where(
            Membership.user_id == user.id,
            Membership.workspace_id == workspace.id,
        )
    )

    if existing_membership:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a workspace member",
        )
    new_membership = Membership(
        user_id=user.id,
        workspace_id=workspace.id,
        role="member",
    )
    try:
        db.add(new_membership)
        db.commit()
        db.refresh(new_membership)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a workspace member",
        )
    return MemberResponse(
        user_id=user.id,
        email=user.email,
        workspace_id=workspace.id,
        role=new_membership.role,
    )


@router.post(
    "/plan",
    response_model=WorkspacePlanResponse,
)
def update_workspace_plan(
    data: WorkspacePlanUpdate,
    membership: Membership = Depends(require_admin),
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
):
    workspace.plan = data.plan
    db.commit()
    db.refresh(workspace)
    return WorkspacePlanResponse(
        workspace_id=workspace.id,
        plan=workspace.plan,
    )
