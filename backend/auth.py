import hmac
import logging
import os
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, Field

import auth_db
import insight_history
from security import (
    AuthConfigurationError,
    create_access_token,
    decode_access_token,
    is_password_hash_supported,
    token_expiry_minutes,
    verify_password,
)


logger = logging.getLogger("insightai.auth")
router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
UNAUTHORIZED_DETAIL = "Authentication required."
INVALID_TOKEN_DETAIL = "Invalid or expired token."
FORBIDDEN_DETAIL = "Your role does not allow this action."
BOOTSTRAP_TOKEN_ENV = "BOOTSTRAP_ADMIN_TOKEN"
INCORRECT_CREDENTIALS_DETAIL = "Incorrect email or password."
SERVICE_UNAVAILABLE_DETAIL = "Sign-in is temporarily unavailable. Please try again later."


def _unauthorized(detail=UNAUTHORIZED_DETAIL):
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _service_unavailable():
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=SERVICE_UNAVAILABLE_DETAIL,
    )


def _bootstrap_token_valid(provided):
    expected = os.environ.get(BOOTSTRAP_TOKEN_ENV, "")
    if not expected:
        return True
    return bool(provided) and hmac.compare_digest(provided, expected)


def get_current_user(token: str | None = Depends(oauth2_scheme)):
    if not token:
        raise _unauthorized()

    payload = decode_access_token(token)
    if payload is None:
        raise _unauthorized(INVALID_TOKEN_DETAIL)

    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as error:
        raise _unauthorized(INVALID_TOKEN_DETAIL) from error

    user = auth_db.get_user_by_id(user_id)
    if user is None or not user["is_active"]:
        raise _unauthorized(INVALID_TOKEN_DETAIL)

    if int(payload.get("ver", -1)) != auth_db.get_token_version(user_id):
        raise _unauthorized("This session has ended. Please sign in again.")

    return user


def require_roles(*allowed_roles):
    def dependency(current_user=Depends(get_current_user)):
        if current_user["role"] not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=FORBIDDEN_DETAIL,
            )
        return current_user

    return dependency


current_admin = require_roles("admin")
current_writer = require_roles("admin", "analyst")


class RegisterRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    full_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    bootstrap_token: str | None = Field(default=None, max_length=256, exclude=True)


class LoginRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=100)
    email: str | None = Field(default=None, pattern=EMAIL_PATTERN, max_length=254)
    current_password: str | None = Field(default=None, max_length=128)
    new_password: str | None = Field(default=None, min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class AdminCreateUserRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    full_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    role: str = Field(default="viewer", max_length=20)
    is_active: bool = True


class AdminUserUpdateRequest(BaseModel):
    role: str | None = Field(default=None, max_length=20)
    is_active: bool | None = None


class AdminPasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=8, max_length=128)
    admin_password: str = Field(min_length=1, max_length=128)
    confirm_reset: bool = False


def _token_response(user):
    token_user = dict(user)
    token_user["token_version"] = auth_db.get_token_version(user["id"])
    public_user = {
        key: value for key, value in token_user.items()
        if key != "token_version"
    }
    return {
        "access_token": create_access_token(token_user),
        "token_type": "bearer",
        "expires_in": token_expiry_minutes() * 60,
        "user": public_user,
    }


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(request: RegisterRequest):
    if auth_db.count_users() == 0 and not _bootstrap_token_valid(
        request.bootstrap_token
    ):
        raise HTTPException(
            status_code=403,
            detail="A valid bootstrap token is required for the first account.",
        )

    try:
        user, is_first_user = auth_db.register_user(
            email=request.email,
            full_name=request.full_name,
            password=request.password,
        )
        if is_first_user:
            insight_history.claim_orphan_insights(user["id"])
    except auth_db.DuplicateEmail as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    return {
        "message": "Account created successfully.",
        "user": user,
    }


@router.post("/auth/login")
def login(request: LoginRequest):
    normalized_email = request.email.strip().lower()

    try:
        user = auth_db.get_user_by_email(normalized_email)

        if user is None:
            logger.info("auth.login.failed reason=user_not_found")
            raise _unauthorized(INCORRECT_CREDENTIALS_DETAIL)

        if not user["is_active"]:
            logger.info(
                "auth.login.failed reason=inactive_account user_id=%s", user["id"]
            )
            raise _unauthorized(INCORRECT_CREDENTIALS_DETAIL)

        stored_hash = auth_db.get_password_hash(user["id"])
        if not stored_hash:
            logger.error(
                "auth.login.failed reason=missing_password_hash user_id=%s", user["id"]
            )
            raise _unauthorized(INCORRECT_CREDENTIALS_DETAIL)

        if not is_password_hash_supported(stored_hash):
            logger.error(
                "auth.login.failed reason=unsupported_password_hash user_id=%s",
                user["id"],
            )
            raise _unauthorized(INCORRECT_CREDENTIALS_DETAIL)

        if not verify_password(request.password, stored_hash):
            logger.info(
                "auth.login.failed reason=incorrect_password user_id=%s", user["id"]
            )
            raise _unauthorized(INCORRECT_CREDENTIALS_DETAIL)

    except sqlite3.Error:
        logger.exception("auth.login.database_failure")
        raise _service_unavailable() from None

    try:
        return _token_response(user)
    except AuthConfigurationError:
        logger.error("auth.login.token_generation_failure user_id=%s", user["id"])
        raise _service_unavailable() from None
    except sqlite3.Error:
        logger.exception(
            "auth.login.token_database_failure user_id=%s", user["id"]
        )
        raise _service_unavailable() from None


@router.get("/auth/me")
def read_current_user(current_user=Depends(get_current_user)):
    return current_user


@router.post("/auth/logout")
def logout(current_user=Depends(get_current_user)):
    auth_db.increment_token_version(current_user["id"])
    return {"message": "Logged out successfully."}


@router.patch("/auth/profile")
def update_profile(
    request: ProfileUpdateRequest,
    current_user=Depends(get_current_user),
):
    if request.new_password and not request.current_password:
        raise HTTPException(
            status_code=400,
            detail="Current password is required to set a new password.",
        )

    if request.current_password:
        stored_hash = auth_db.get_password_hash(current_user["id"])
        if not stored_hash or not verify_password(
            request.current_password, stored_hash
        ):
            raise HTTPException(
                status_code=400,
                detail="Current password is incorrect.",
            )

    try:
        user = auth_db.update_user(
            current_user["id"],
            full_name=request.full_name,
            email=request.email,
            password=request.new_password,
        )
    except auth_db.DuplicateEmail as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    return {
        "message": (
            "Profile updated. Please sign in again."
            if request.new_password
            else "Profile updated successfully."
        ),
        "user": user,
    }


@router.post("/auth/change-password")
def change_password(
    request: ChangePasswordRequest,
    current_user=Depends(get_current_user),
):
    stored_hash = auth_db.get_password_hash(current_user["id"])
    if not stored_hash or not verify_password(
        request.current_password, stored_hash
    ):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")

    auth_db.update_user(
        current_user["id"], password=request.new_password
    )
    return {"message": "Password updated. Please sign in again."}


@router.get("/admin/users")
def admin_list_users(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user=Depends(current_admin),
):
    return auth_db.list_users(limit=limit, offset=offset)


@router.post("/admin/users", status_code=status.HTTP_201_CREATED)
def admin_create_user(
    request: AdminCreateUserRequest,
    current_user=Depends(current_admin),
):
    if request.role not in auth_db.ROLES:
        raise HTTPException(status_code=400, detail="Unsupported role.")

    try:
        user = auth_db.create_user(
            email=request.email,
            full_name=request.full_name,
            password=request.password,
            role=request.role,
            is_active=request.is_active,
        )
    except auth_db.DuplicateEmail as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    return {"message": "User created successfully.", "user": user}


@router.patch("/admin/users/{user_id}")
def admin_update_user(
    user_id: int,
    request: AdminUserUpdateRequest,
    current_user=Depends(current_admin),
):
    if request.role is not None and request.role not in auth_db.ROLES:
        raise HTTPException(status_code=400, detail="Unsupported role.")

    target = auth_db.get_user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if user_id == current_user["id"] and request.is_active is False:
        raise HTTPException(
            status_code=400, detail="Administrators cannot deactivate themselves."
        )
    if user_id == current_user["id"] and request.role not in (None, "admin"):
        raise HTTPException(
            status_code=400, detail="Administrators cannot demote themselves."
        )

    removing_last_admin = target["role"] == "admin" and (
        (request.role is not None and request.role != "admin")
        or request.is_active is False
    )
    if removing_last_admin and auth_db.count_active_admins() <= 1:
        raise HTTPException(
            status_code=400,
            detail="At least one active administrator must remain.",
        )

    try:
        if request.role is not None:
            user = auth_db.set_role(user_id, request.role)
        else:
            user = auth_db.get_user_by_id(user_id)
        if request.is_active is not None:
            user = auth_db.set_active(user_id, request.is_active)
    except auth_db.UserNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error

    return {"message": "User updated successfully.", "user": user}


@router.get("/admin/users/{user_id}/password-status")
def admin_password_status(
    user_id: int,
    current_user=Depends(current_admin),
):
    target = auth_db.get_user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    stored_hash = auth_db.get_password_hash(user_id)
    return {
        "user_id": user_id,
        "password_hash_supported": bool(
            stored_hash and is_password_hash_supported(stored_hash)
        ),
    }


@router.post("/admin/users/{user_id}/reset-password")
def admin_reset_password(
    user_id: int,
    request: AdminPasswordResetRequest,
    current_user=Depends(current_admin),
):
    if not request.confirm_reset:
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation is required to reset a password.",
        )

    target = auth_db.get_user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    admin_hash = auth_db.get_password_hash(current_user["id"])
    if not admin_hash or not verify_password(request.admin_password, admin_hash):
        raise HTTPException(
            status_code=403, detail="Administrator password is incorrect."
        )

    try:
        auth_db.update_user(user_id, password=request.new_password)
    except auth_db.UserNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error

    logger.warning(
        "auth.admin_password_reset admin_id=%s target_id=%s",
        current_user["id"],
        user_id,
    )
    return {"message": "Password reset. The user must sign in again."}
