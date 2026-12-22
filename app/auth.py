from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import func, select

from app import schemas as s
from app.models import Account
from app.security import (
    DUMMY_HASH,
    AdminAccount,
    CurrentAccount,
    Db,
    create_token,
    password_hasher,
    unauthorized,
)
from app.services import get_or_404, list_records, save

router = APIRouter(tags=["Authentication"])


@router.post("/auth/login", response_model=s.Token)
def login(db: Db, payload: s.LoginRequest):
    account = db.scalar(
        select(Account).where(func.lower(Account.email) == str(payload.email).lower())
    )
    valid = password_hasher.verify(payload.password, account.password_hash if account else DUMMY_HASH)
    if not valid or account is None or not account.is_active:
        raise unauthorized()
    return s.Token(access_token=create_token(account.id, account.token_version))


@router.get("/auth/me", response_model=s.AccountRead)
def me(account: CurrentAccount):
    return account


@router.post("/auth/register", response_model=s.AccountRead, status_code=201)
def register(payload: s.AccountCreate, db: Db, admin: AdminAccount):
    """Register an employee. Only an administrator can create accounts."""
    account = Account(
        full_name=payload.full_name,
        email=str(payload.email).lower(),
        password_hash=password_hasher.hash(payload.password),
        system_role=payload.system_role,
    )
    return save(db, account)


@router.get("/accounts", response_model=list[s.AccountRead], tags=["Accounts"])
def accounts(
    db: Db,
    account: CurrentAccount,
    q: Annotated[str | None, Query(max_length=200)] = None,
    system_role: s.Role | None = None,
    is_active: bool | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    filters = []
    if q:
        filters.append(Account.full_name.icontains(q, autoescape=True) | Account.email.icontains(q, autoescape=True))
    if system_role is not None:
        filters.append(Account.system_role == system_role)
    if is_active is not None:
        filters.append(Account.is_active == is_active)
    return list_records(db, Account, offset, limit, *filters)


@router.patch("/auth/me", response_model=s.AccountRead)
def edit_profile(payload: s.ProfileUpdate, db: Db, account: CurrentAccount):
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(account, field, str(value).lower() if field == "email" else value)
    return save(db, account)


@router.post("/auth/logout", status_code=204)
def logout(db: Db, account: CurrentAccount):
    # Atomic increment also protects against simultaneous logout/password changes.
    account.token_version = Account.token_version + 1
    save(db, account)
    return Response(status_code=204)


@router.post("/auth/change-password", status_code=204)
def change_password(payload: s.PasswordChange, db: Db, account: CurrentAccount):
    db.refresh(account, with_for_update=True)
    if not password_hasher.verify(payload.current_password, account.password_hash):
        raise unauthorized()
    account.password_hash = password_hasher.hash(payload.new_password)
    account.token_version = Account.token_version + 1
    save(db, account)
    return Response(status_code=204)


@router.patch("/accounts/{account_id}/access", response_model=s.AccountRead, tags=["Accounts"])
def access(account_id: int, payload: s.AccountAccessUpdate, db: Db, admin: AdminAccount):
    target = get_or_404(db, Account, account_id, lock=True)
    if target.id == admin.id and (payload.is_active is False or payload.system_role == "curator"):
        raise HTTPException(409, "You cannot disable or demote your own administrator account")
    # Also invalidate pre-upgrade sessions when re-enabling a previously disabled account.
    if payload.is_active is not None and payload.is_active != target.is_active:
        target.token_version = Account.token_version + 1
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(target, field, value)
    return save(db, target)
