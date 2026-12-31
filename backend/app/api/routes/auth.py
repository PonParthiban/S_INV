from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.rate_limit import enforce_rate_limit, get_client_ip
from app.core.security import (
    constant_time_equals,
    create_access_token,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.models.auth_session import RefreshTokenSession
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    LogoutAllResponse,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_origin(raw: str) -> str:
    parts = urlsplit(raw.strip())
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def _verify_origin(request: Request) -> None:
    """Reject cookie-authenticated requests coming from untrusted browser origins."""
    settings = get_settings()
    allowed = {_normalize_origin(o) for o in settings.cors_origins_list if _normalize_origin(o)}
    origin = request.headers.get("origin")
    if origin is not None:
        if _normalize_origin(origin) not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted request origin",
            )
        return

    referer = request.headers.get("referer")
    if referer is not None:
        if _normalize_origin(referer) not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted request referer",
            )


def _verify_csrf(request: Request, session: RefreshTokenSession) -> None:
    """Verify Origin/Referer plus session-bound double-submit CSRF token."""
    _verify_origin(request)
    settings = get_settings()
    header_token = (request.headers.get(settings.csrf_header_name) or "").strip()
    if not header_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing CSRF token",
        )
    cookie_token = (request.cookies.get(settings.csrf_cookie_name) or "").strip()
    if cookie_token and not constant_time_equals(cookie_token, header_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid CSRF token",
        )
    if not constant_time_equals(hash_opaque_token(header_token), session.csrf_token_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid CSRF token",
        )


def _set_auth_cookies(response: Response, raw_refresh: str, raw_csrf: str) -> None:
    settings = get_settings()
    max_age = settings.refresh_token_expire_days * 86400
    cookie_kwargs = {
        "max_age": max_age,
        "secure": settings.effective_cookie_secure,
        "samesite": settings.normalized_cookie_samesite,
    }
    if settings.cookie_domain.strip():
        cookie_kwargs["domain"] = settings.cookie_domain.strip()

    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw_refresh,
        httponly=True,
        path=settings.refresh_cookie_path,
        **cookie_kwargs,
    )
    # Double-submit CSRF cookie is intentionally readable by JS on the app origin.
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=raw_csrf,
        httponly=False,
        path="/",
        **cookie_kwargs,
    )


def _clear_auth_cookies(response: Response) -> None:
    settings = get_settings()
    domain = settings.cookie_domain.strip() or None
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=settings.refresh_cookie_path,
        domain=domain,
        secure=settings.effective_cookie_secure,
        httponly=True,
        samesite=settings.normalized_cookie_samesite,
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        domain=domain,
        secure=settings.effective_cookie_secure,
        httponly=False,
        samesite=settings.normalized_cookie_samesite,
    )


def _issue_session(
    db: Session,
    user_id: uuid.UUID,
    family_id: uuid.UUID | None = None,
) -> tuple[RefreshTokenSession, str, str]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    raw_refresh = generate_opaque_token(48)
    raw_csrf = generate_opaque_token(32)
    session = RefreshTokenSession(
        user_id=user_id,
        family_id=family_id or uuid.uuid4(),
        token_hash=hash_opaque_token(raw_refresh),
        csrf_token_hash=hash_opaque_token(raw_csrf),
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(session)
    db.flush()
    return session, raw_refresh, raw_csrf


def _revoke_family(db: Session, family_id: uuid.UUID, reason: str, now: datetime) -> None:
    db.execute(
        update(RefreshTokenSession)
        .where(
            RefreshTokenSession.family_id == family_id,
            RefreshTokenSession.revoked_at.is_(None),
        )
        .values(revoked_at=now, revocation_reason=reason)
    )


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)) -> User:
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"auth:register:ip:{client_ip}", settings.rate_limit_auth_register_per_minute)

    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    user = User(
        email=payload.email,
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )
    db.refresh(user)
    return user


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"auth:login:ip:{client_ip}", settings.rate_limit_auth_login_per_minute)
    enforce_rate_limit(
        f"auth:login:email:{hash_opaque_token(payload.email)[:24]}",
        settings.rate_limit_auth_login_per_minute,
    )

    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise _unauthorized("Invalid email or password")

    try:
        session, raw_refresh, raw_csrf = _issue_session(db, user.id)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise

    token = create_access_token(subject=str(user.id), session_id=str(session.family_id))
    _set_auth_cookies(response, raw_refresh, raw_csrf)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        csrf_token=raw_csrf,
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"auth:refresh:ip:{client_ip}", settings.rate_limit_auth_refresh_per_minute)

    raw_refresh = request.cookies.get(settings.refresh_cookie_name)
    if not raw_refresh:
        _clear_auth_cookies(response)
        raise _unauthorized("Missing refresh token")

    token_hash = hash_opaque_token(raw_refresh)
    enforce_rate_limit(
        f"auth:refresh:tok:{token_hash[:24]}",
        settings.rate_limit_auth_refresh_per_minute,
    )

    session = db.scalar(
        select(RefreshTokenSession)
        .where(RefreshTokenSession.token_hash == token_hash)
        .with_for_update()
    )
    if session is None:
        _clear_auth_cookies(response)
        raise _unauthorized("Invalid refresh token")

    now = datetime.now(timezone.utc)

    # Reuse detection: if an already-rotated token is presented again, revoke the whole family.
    if session.replaced_by_id is not None or session.revocation_reason == "rotated":
        _revoke_family(db, session.family_id, "reuse_detected", now)
        db.commit()
        _clear_auth_cookies(response)
        raise _unauthorized("Refresh token reuse detected. Please sign in again.")

    if session.revoked_at is not None:
        _clear_auth_cookies(response)
        raise _unauthorized("Refresh token has been revoked")

    if _as_utc(session.expires_at) <= now:
        session.revoked_at = now
        session.revocation_reason = "expired"
        db.commit()
        _clear_auth_cookies(response)
        raise _unauthorized("Refresh token has expired")

    # Verify CSRF before rotating so an attacker cannot trigger rotation without the CSRF token.
    _verify_csrf(request, session)

    user = db.get(User, session.user_id)
    if user is None:
        _revoke_family(db, session.family_id, "user_disabled", now)
        db.commit()
        _clear_auth_cookies(response)
        raise _unauthorized("User not found")

    try:
        new_session, new_raw_refresh, new_raw_csrf = _issue_session(
            db,
            user.id,
            family_id=session.family_id,
        )
        session.revoked_at = now
        session.revocation_reason = "rotated"
        session.replaced_by_id = new_session.id
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise

    access_token = create_access_token(subject=str(user.id), session_id=str(new_session.family_id))
    _set_auth_cookies(response, new_raw_refresh, new_raw_csrf)
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        csrf_token=new_raw_csrf,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Response:
    settings = get_settings()
    raw_refresh = request.cookies.get(settings.refresh_cookie_name)
    if raw_refresh:
        token_hash = hash_opaque_token(raw_refresh)
        session = db.scalar(
            select(RefreshTokenSession)
            .where(RefreshTokenSession.token_hash == token_hash)
            .with_for_update()
        )
        if session is not None:
            _verify_csrf(request, session)
            now = datetime.now(timezone.utc)
            _revoke_family(db, session.family_id, "logout", now)
            try:
                db.commit()
            except SQLAlchemyError:
                db.rollback()
                raise

    _clear_auth_cookies(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/logout-all", response_model=LogoutAllResponse)
def logout_all_sessions(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LogoutAllResponse:
    """Revoke all active refresh sessions for the authenticated user."""
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(RefreshTokenSession)
        .where(
            RefreshTokenSession.user_id == current_user.id,
            RefreshTokenSession.revoked_at.is_(None),
        )
        .values(revoked_at=now, revocation_reason="logout_all")
    )
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    _clear_auth_cookies(response)
    return LogoutAllResponse(revoked_sessions=int(result.rowcount or 0))


@router.get("/me", response_model=UserResponse)
def get_me(request: Request, current_user: User = Depends(get_current_user)) -> User:
    settings = get_settings()
    client_ip = get_client_ip(request)
    enforce_rate_limit(f"auth:me:ip:{client_ip}", settings.rate_limit_auth_me_per_minute)
    return current_user
