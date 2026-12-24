"""Sign-up (citizens only), login and the current user."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import get_db
from app.deps import client_ip, get_current_user
from app.models import Role, User
from app.schemas import CitizenRegister, Token, UserOut
from app.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register_citizen(body: CitizenRegister, request: Request, db: Session = Depends(get_db)) -> User:
    """Public sign-up. Always creates a citizen; officials are created by a system admin."""
    email = body.email.lower()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(email=email, full_name=body.full_name.strip(),
                password_hash=hash_password(body.password), role=Role.CITIZEN)
    db.add(user)
    db.flush()
    audit.record(db, "user.register", actor=user, entity_type="user", entity_id=user.id,
                 client_ip=client_ip(request))
    db.commit()
    return user


@router.post("/login", response_model=Token)
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)) -> Token:
    email = form.username.lower()
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    password_ok = verify_password(form.password, user.password_hash if user else None)

    if user is None or not password_ok or not user.is_active:
        audit.record_now(
            db, "auth.login", actor=user, outcome="failure", client_ip=client_ip(request),
            # Never store the password; store only a reason code.
            details={"reason": "inactive" if (user and password_ok) else "bad_credentials"},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    audit.record_now(db, "auth.login", actor=user, client_ip=client_ip(request))
    settings = get_settings()
    return Token(
        access_token=create_access_token(user.id, user.role.value, user.department_id),
        expires_in_minutes=settings.access_token_minutes,
    )


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user
