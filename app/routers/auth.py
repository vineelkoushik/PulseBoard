import re
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.database import get_db
from app.deps import get_current_user, get_current_membership, get_current_workspace
from app.models.user import User
from app.models.workspace import Workspace
from app.models.membership import Membership
from app.schemas.auth import (
    SignupRequest,
    SignupResponse,
    LoginRequest,
    LoginResponse,
    MeResponse,
)
from app.security import (
    hash_password,
    verify_password,
    create_access_token,
)
from app.services.login_rate_limit import (
    LoginRateLimitUnavailable,
    get_login_retry_after,
    record_failed_login,
    clear_email_failures,
)


router = APIRouter(prefix="/auth", tags=["Authentication"])


def create_workspace_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "workspace"


def rate_limit_error(retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many failed login attempts. Try again later.",
        headers={"Retry-After": str(retry_after)},
    )


def rate_limit_unavailable_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Login protection is temporarily unavailable. Please try again.",
    )


@router.post(
    "/signup",
    response_model=SignupResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(data: SignupRequest, db: Session = Depends(get_db)):
    existing_user = db.scalar(
        select(User).where(User.email == data.email)
    )

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    try:
        slug = create_workspace_slug(data.workspace_name)
        existing_workspace = db.scalar(
            select(Workspace).where(Workspace.slug == slug)
        )

        if existing_workspace:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace name already taken",
            )

        user = User(
            email=data.email,
            password_hash=hash_password(data.password),
        )
        workspace = Workspace(
            name=data.workspace_name,
            slug=slug,
            plan="free",
        )

        db.add_all([user, workspace])
        db.flush()

        membership = Membership(
            user_id=user.id,
            workspace_id=workspace.id,
            role="admin",
        )

        db.add(membership)
        db.commit()
        db.refresh(user)
        db.refresh(workspace)

        return SignupResponse(
            user_id=user.id,
            email=user.email,
            workspace_id=workspace.id,
            workspace_name=workspace.name,
            workspace_slug=workspace.slug,
            role=membership.role,
        )

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or workspace name already registered",
        )
    except Exception:
        db.rollback()
        raise


@router.post("/login", response_model=LoginResponse)
def login(
    data: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    ip_address = request.client.host if request.client else "unknown"

    try:
        retry_after = get_login_retry_after(
            data.email,
            ip_address,
        )

        if retry_after is not None:
            raise rate_limit_error(retry_after)

        user = db.scalar(
            select(User).where(User.email == data.email)
        )

        if not user or not verify_password(
            data.password,
            user.password_hash,
        ):
            retry_after = record_failed_login(
                data.email,
                ip_address,
            )

            if retry_after is not None:
                raise rate_limit_error(retry_after)

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        clear_email_failures(data.email)

    except LoginRateLimitUnavailable:
        raise rate_limit_unavailable_error()

    access_token = create_access_token(
        {"sub": str(user.id)}
    )

    return LoginResponse(
        access_token=access_token,
        token_type="bearer",
    )


@router.get("/me", response_model=MeResponse)
def get_me(
    current_user: User = Depends(get_current_user),
    membership: Membership = Depends(get_current_membership),
    workspace: Workspace = Depends(get_current_workspace),
):
    return MeResponse(
        user_id=current_user.id,
        email=current_user.email,
        workspace_id=workspace.id,
        workspace_name=workspace.name,
        role=membership.role,
    )
