"""User administration and audit-log access (system admins only)."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.deps import client_ip, require_roles
from app.models import DEPARTMENT_ROLES, AuditLog, Department, Role, User
from app.schemas import AuditEntryOut, UserCreate, UserOut
from app.security import hash_password

router = APIRouter(prefix="/admin", tags=["admin"])
admin_only = require_roles(Role.SYSTEM_ADMIN)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db),
                actor: User = Depends(admin_only)) -> User:
    department_id = None
    if body.role in DEPARTMENT_ROLES:
        if not body.department_code:
            raise HTTPException(status_code=422, detail="Department roles need a department_code")
        dept = db.scalar(select(Department).where(Department.code == body.department_code))
        if dept is None:
            raise HTTPException(status_code=422, detail="Unknown department_code")
        department_id = dept.id
    elif body.department_code:
        raise HTTPException(status_code=422, detail="Only department roles belong to a department")

    email = body.email.lower()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(email=email, full_name=body.full_name.strip(), password_hash=hash_password(body.password),
                role=body.role, department_id=department_id)
    db.add(user)
    db.flush()
    audit.record(db, "user.create", actor=actor, entity_type="user", entity_id=user.id,
                 client_ip=client_ip(request),
                 details={"role": body.role.value, "department_code": body.department_code})
    db.commit()
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(admin_only),
               limit: int = Query(100, le=500), offset: int = 0) -> list[User]:
    return list(db.scalars(select(User).order_by(User.id).limit(limit).offset(offset)))


@router.post("/users/{user_id}/deactivate", response_model=UserOut)
def deactivate_user(user_id: int, request: Request, db: Session = Depends(get_db),
                    actor: User = Depends(admin_only)) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == actor.id:
        raise HTTPException(status_code=400, detail="You cannot deactivate yourself")
    user.is_active = False
    audit.record(db, "user.deactivate", actor=actor, entity_type="user", entity_id=user.id,
                 client_ip=client_ip(request))
    db.commit()
    return user


@router.get("/audit", response_model=list[AuditEntryOut])
def read_audit_log(db: Session = Depends(get_db), _: User = Depends(admin_only),
                   action: str | None = None, entity_type: str | None = None,
                   limit: int = Query(100, le=1000), offset: int = 0) -> list[AuditLog]:
    q = select(AuditLog).order_by(AuditLog.id.desc())
    if action:
        q = q.where(AuditLog.action == action)
    if entity_type:
        q = q.where(AuditLog.entity_type == entity_type)
    return list(db.scalars(q.limit(limit).offset(offset)))
