from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Body, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, security
from app.core.config import settings
from app.core.rate_limiter import rate_limit
from app.core.security import (
    create_access_token,
    create_refresh_token,
    get_password_hash,
    hash_token,
    verify_password,
)
from app.db.session import get_db
from app.models.refresh_token import RefreshToken, RevokedAccessToken
from app.models.user import User
from app.schemas.user import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    Token,
    UserCreate,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_token_pair(user: User, db: Session) -> Token:
    """Create a short-lived access JWT and a persisted, hashed refresh token."""
    access_token = create_access_token(subject=user.id)
    raw_refresh_token = create_refresh_token()

    refresh_record = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh_token),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(refresh_record)
    db.commit()

    return Token(
        access_token=access_token,
        refresh_token=raw_refresh_token,
        token_type="bearer",
    )


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit(max_requests=5, window_seconds=60, scope="auth_register"))],
)
def register(user_in: UserCreate, db: Session = Depends(get_db)):
    """
    Register a new user account.
    Checks for email uniqueness, hashes the password, and creates the user.
    """
    existing_user = db.query(User).filter(User.email == user_in.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email already exists."
        )

    user = User(
        email=user_in.email,
        hashed_password=get_password_hash(user_in.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post(
    "/login",
    response_model=Token,
    dependencies=[Depends(rate_limit(max_requests=10, window_seconds=60, scope="auth_login"))],
)
def login(login_in: LoginRequest, db: Session = Depends(get_db)):
    """
    Authenticate user credentials and return an access + refresh token pair.
    """
    user = db.query(User).filter(User.email == login_in.email).first()
    if not user or not verify_password(login_in.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return _issue_token_pair(user, db)


@router.post(
    "/refresh",
    response_model=Token,
    dependencies=[Depends(rate_limit(max_requests=20, window_seconds=60, scope="auth_refresh"))],
)
def refresh_tokens(payload: RefreshRequest, db: Session = Depends(get_db)):
    """
    Rotate a valid refresh token for a brand-new access + refresh token pair.
    Detects reuse of already-revoked tokens and revokes all user sessions if compromised.
    """
    token_hash = hash_token(payload.refresh_token)
    stored_token = db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()

    if not stored_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    if stored_token.revoked:
        # Reuse detection: revoke all active refresh tokens for this user
        db.query(RefreshToken).filter(
            RefreshToken.user_id == stored_token.user_id,
            RefreshToken.revoked.is_(False),
        ).update({"revoked": True})
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has already been revoked.",
        )

    now = datetime.now(timezone.utc)
    expires_at = stored_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at <= now:
        stored_token.revoked = True
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired.",
        )

    user = db.query(User).filter(User.id == stored_token.user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found.",
        )

    # Rotate: revoke the used refresh token before issuing a new pair
    stored_token.revoked = True
    return _issue_token_pair(user, db)


@router.post("/logout", status_code=status.HTTP_200_OK)
def logout(
    payload: LogoutRequest | None = Body(default=None),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Revoke the current access token (by jti) and revoke the provided refresh token
    (or all active refresh tokens for the user if none is specified).
    """
    try:
        decoded = jwt.decode(
            credentials.credentials,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
        )
        jti = decoded.get("jti")
        exp = decoded.get("exp")
        if jti and exp:
            expires_at = datetime.fromtimestamp(exp, tz=timezone.utc)
            if not db.query(RevokedAccessToken).filter(RevokedAccessToken.jti == jti).first():
                db.add(RevokedAccessToken(jti=jti, expires_at=expires_at))
    except JWTError:
        pass

    if payload and payload.refresh_token:
        token_hash = hash_token(payload.refresh_token)
        db.query(RefreshToken).filter(
            RefreshToken.user_id == current_user.id,
            RefreshToken.token_hash == token_hash,
        ).update({"revoked": True})
    else:
        db.query(RefreshToken).filter(
            RefreshToken.user_id == current_user.id,
            RefreshToken.revoked.is_(False),
        ).update({"revoked": True})

    db.commit()
    return {"detail": "Successfully logged out."}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    """
    Retrieve details of the currently authenticated user.
    """
    return current_user
