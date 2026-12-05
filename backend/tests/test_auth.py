import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient

import config
import main
from security import TOKEN_TYPE, get_secret_key, is_password_hash_supported

PASSWORD = "StrongPass123!"


@pytest.fixture
def client():
    main.app.dependency_overrides.clear()
    return TestClient(main.app)


def register(client, email, role="viewer", password=PASSWORD, bootstrap_token=None):
    payload = {
        "email": email,
        "full_name": "Auth Test User",
        "password": password,
        "role": role,
    }
    if bootstrap_token is not None:
        payload["bootstrap_token"] = bootstrap_token
    return client.post("/auth/register", json=payload)


def login(client, email, password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def bootstrap_admin(client, email="admin@example.com"):
    response = register(client, email)
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "admin"
    return login(client, email).json()["access_token"]


def test_first_account_becomes_admin_regardless_of_submitted_role(client):
    response = register(client, "first@example.com", role="viewer")
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "admin"


def test_registration_login_and_authenticated_me(client):
    admin_token = bootstrap_admin(client)

    response = client.get("/auth/me", headers=headers(admin_token))
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "admin@example.com"
    assert body["role"] == "admin"
    assert "password" not in str(body).lower()


def test_duplicate_registration_and_public_role_escalation(client):
    bootstrap_admin(client)

    duplicate = register(client, "ADMIN@example.com", role="viewer")
    assert duplicate.status_code == 409

    for email, submitted_role in (
        ("analyst@example.com", "analyst"),
        ("admin2@example.com", "admin"),
    ):
        response = register(client, email, role=submitted_role)
        assert response.status_code == 201
        assert response.json()["user"]["role"] == "viewer"


def test_invalid_credentials_are_rejected(client):
    bootstrap_admin(client)

    wrong_password = login(client, "admin@example.com", "WrongPass123!")
    assert wrong_password.status_code == 401

    unknown_user = login(client, "missing@example.com")
    assert unknown_user.status_code == 401


def test_protected_api_requires_token(client):
    assert client.get("/history").status_code == 401
    assert client.get("/reports").status_code == 401
    assert client.get("/health").status_code == 200


def test_expired_token_is_rejected(client):
    token = bootstrap_admin(client)
    user = client.get("/auth/me", headers=headers(token)).json()

    expired = jwt.encode(
        {
            "sub": str(user["id"]),
            "role": user["role"],
            "ver": 0,
            "type": TOKEN_TYPE,
            "iat": datetime.now(timezone.utc) - timedelta(minutes=10),
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
        },
        get_secret_key(),
        algorithm="HS256",
    )

    response = client.get("/auth/me", headers=headers(expired))
    assert response.status_code == 401
    assert "expired" in response.json()["detail"].lower()


def test_viewer_permissions_and_admin_role_management(client):
    admin_token = bootstrap_admin(client)
    admin_headers = headers(admin_token)

    analyst = client.post(
        "/admin/users",
        headers=admin_headers,
        json={
            "email": "analyst@example.com",
            "full_name": "Analyst User",
            "password": PASSWORD,
            "role": "analyst",
        },
    )
    viewer = client.post(
        "/admin/users",
        headers=admin_headers,
        json={
            "email": "viewer@example.com",
            "full_name": "Viewer User",
            "password": PASSWORD,
            "role": "viewer",
        },
    )
    assert analyst.status_code == 201
    assert viewer.status_code == 201

    viewer_token = login(client, "viewer@example.com").json()["access_token"]
    viewer_headers = headers(viewer_token)
    analyst_token = login(client, "analyst@example.com").json()["access_token"]

    assert client.get("/admin/users", headers=viewer_headers).status_code == 403
    assert client.get("/admin/users", headers=admin_headers).status_code == 200

    csv_file = {
        "file": (
            "sales.csv",
            b"Date,Product,Region,Sales,Profit,Quantity\n"
            b"2024-01-01,Mobile,North,100,20,1\n"
            b"2024-01-02,Laptop,South,200,40,2\n",
            "text/csv",
        )
    }
    assert client.post("/upload", headers=viewer_headers, files=csv_file).status_code == 403
    assert client.post("/reports", headers=viewer_headers, json={}).status_code == 403
    assert client.get("/insights", headers=viewer_headers).status_code == 403
    assert client.get("/insights?save=false", headers=viewer_headers).status_code == 400

    assert client.post(
        "/upload", headers=headers(analyst_token), files=csv_file
    ).status_code == 200
    assert client.post(
        "/reports", headers=headers(analyst_token), json={}
    ).status_code == 201

    promoted = client.patch(
        f"/admin/users/{viewer.json()['user']['id']}",
        headers=admin_headers,
        json={"role": "analyst"},
    )
    assert promoted.status_code == 200
    assert promoted.json()["user"]["role"] == "analyst"


def test_logout_invalidates_existing_token(client):
    token = bootstrap_admin(client)

    assert client.get("/auth/me", headers=headers(token)).status_code == 200
    assert client.post("/auth/logout", headers=headers(token)).status_code == 200
    assert client.get("/auth/me", headers=headers(token)).status_code == 401


def test_viewer_exports_do_not_create_saved_insights(client):
    admin_token = bootstrap_admin(client)
    admin_headers = headers(admin_token)

    created = client.post(
        "/admin/users",
        headers=admin_headers,
        json={
            "email": "temporary@example.com",
            "full_name": "Temporary Analyst",
            "password": PASSWORD,
            "role": "analyst",
        },
    )
    user_id = created.json()["user"]["id"]
    analyst_token = login(client, "temporary@example.com").json()["access_token"]

    upload = client.post(
        "/upload",
        headers=headers(analyst_token),
        files={
            "file": (
                "sales.csv",
                b"Date,Product,Region,Sales,Profit,Quantity\n"
                b"2024-01-01,Mobile,North,100,20,1\n"
                b"2024-01-02,Laptop,South,200,40,2\n",
                "text/csv",
            )
        },
    )
    assert upload.status_code == 200

    client.patch(
        f"/admin/users/{user_id}",
        headers=admin_headers,
        json={"role": "viewer"},
    )

    response = client.get(
        "/reports/current/pdf", headers=headers(analyst_token)
    )
    assert response.status_code == 200

    kinds = [
        item["kind"]
        for item in client.get(
            "/history", headers=headers(analyst_token)
        ).json()["items"]
    ]
    assert kinds == ["upload_analysis"]


def test_password_change_and_profile_update(client):
    token = bootstrap_admin(client)
    auth_headers = headers(token)

    profile = client.patch(
        "/auth/profile",
        headers=auth_headers,
        json={"full_name": "Renamed Admin", "email": "admin2@example.com"},
    )
    assert profile.status_code == 200
    assert profile.json()["user"]["full_name"] == "Renamed Admin"

    change = client.post(
        "/auth/change-password",
        headers=auth_headers,
        json={"current_password": PASSWORD, "new_password": "NewStrongPass123!"},
    )
    assert change.status_code == 200
    assert client.get("/auth/me", headers=auth_headers).status_code == 401
    assert login(client, "admin2@example.com", "NewStrongPass123!").status_code == 200


def test_legacy_records_are_preserved_and_claimed_by_first_admin(client):
    db_path = os.environ["INSIGHTS_DB_PATH"]
    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TABLE insight_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            filename TEXT NOT NULL,
            dataset_hash TEXT,
            record_count INTEGER,
            payload TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        INSERT INTO insight_history
            (created_at, kind, filename, dataset_hash, record_count, payload)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            "2026-01-01T00:00:00+00:00",
            "business_report",
            "legacy.csv",
            "legacy-hash",
            10,
            '{"report_version": 1, "title": "Legacy"}',
        ),
    )
    connection.execute("PRAGMA user_version = 1")
    connection.commit()
    connection.close()

    token = bootstrap_admin(client)
    auth_headers = headers(token)

    listing = client.get("/history", headers=auth_headers).json()
    assert listing["total"] == 1
    assert listing["items"][0]["filename"] == "legacy.csv"

    detail = client.get("/history/1", headers=auth_headers).json()
    assert detail["payload"]["title"] == "Legacy"

    connection = sqlite3.connect(db_path)
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    owner_id = connection.execute(
        "SELECT owner_id FROM insight_history WHERE id = 1"
    ).fetchone()[0]
    connection.close()
    assert version >= 3  # workspace isolation + dataset sharing migrations
    assert owner_id == 1


def test_all_roles_login_and_access_restrictions(client):
    admin_token = bootstrap_admin(client)
    admin_headers = headers(admin_token)

    for email, role in (
        ("analyst@example.com", "analyst"),
        ("viewer@example.com", "viewer"),
    ):
        created = client.post(
            "/admin/users",
            headers=admin_headers,
            json={
                "email": email,
                "full_name": f"{role.title()} User",
                "password": PASSWORD,
                "role": role,
            },
        )
        assert created.status_code == 201

    analyst_login = login(client, "analyst@example.com")
    viewer_login = login(client, "viewer@example.com")
    assert analyst_login.status_code == 200
    assert viewer_login.status_code == 200

    analyst_headers = headers(analyst_login.json()["access_token"])
    viewer_headers = headers(viewer_login.json()["access_token"])

    assert client.get("/auth/me", headers=admin_headers).json()["role"] == "admin"
    assert client.get("/auth/me", headers=analyst_headers).json()["role"] == "analyst"
    assert client.get("/auth/me", headers=viewer_headers).json()["role"] == "viewer"

    assert client.get("/admin/users", headers=admin_headers).status_code == 200
    assert client.get("/admin/users", headers=analyst_headers).status_code == 403
    assert client.get("/admin/users", headers=viewer_headers).status_code == 403

    assert client.get("/reports", headers=viewer_headers).status_code == 200
    assert client.get("/history", headers=viewer_headers).status_code == 200
    assert client.get("/insights?save=false", headers=viewer_headers).status_code == 400

    csv_file = {
        "file": (
            "sales.csv",
            b"Date,Product,Region,Sales,Profit,Quantity\n"
            b"2024-01-01,Mobile,North,100,20,1\n"
            b"2024-01-02,Laptop,South,200,40,2\n",
            "text/csv",
        )
    }
    assert client.post("/upload", headers=analyst_headers, files=csv_file).status_code == 200
    assert client.post("/reports", headers=analyst_headers, json={}).status_code == 201
    assert client.post("/upload", headers=viewer_headers, files=csv_file).status_code == 403
    assert client.post("/reports", headers=viewer_headers, json={}).status_code == 403

    target_id = client.get("/admin/users", headers=admin_headers).json()["items"][0]["id"]
    promotion = client.patch(
        f"/admin/users/{target_id}",
        headers=analyst_headers,
        json={"role": "admin"},
    )
    assert promotion.status_code == 403


def test_invalid_password_returns_meaningful_error(client):
    bootstrap_admin(client)
    response = login(client, "admin@example.com", "WrongPass123!")
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect email or password."


def test_relogin_after_logout_produces_usable_token(client):
    bootstrap_admin(client)
    first = login(client, "admin@example.com")
    first_headers = headers(first.json()["access_token"])

    assert client.post("/auth/logout", headers=first_headers).status_code == 200
    assert client.get("/auth/me", headers=first_headers).status_code == 401

    second = login(client, "admin@example.com")
    assert second.status_code == 200
    assert client.get(
        "/auth/me", headers=headers(second.json()["access_token"])
    ).status_code == 200


def test_relogin_after_password_change_produces_usable_token(client):
    token = bootstrap_admin(client)
    changed = client.post(
        "/auth/change-password",
        headers=headers(token),
        json={"current_password": PASSWORD, "new_password": "NewStrongPass123!"},
    )
    assert changed.status_code == 200

    relogin = login(client, "admin@example.com", "NewStrongPass123!")
    assert relogin.status_code == 200
    assert client.get(
        "/auth/me", headers=headers(relogin.json()["access_token"])
    ).status_code == 200


def test_bootstrap_token_is_required_when_configured(client, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_TOKEN", "one-time-bootstrap-secret")

    rejected = register(client, "admin@example.com", bootstrap_token="wrong")
    assert rejected.status_code == 403

    accepted = register(
        client, "admin@example.com", bootstrap_token="one-time-bootstrap-secret"
    )
    assert accepted.status_code == 201
    assert accepted.json()["user"]["role"] == "admin"

    later = register(client, "viewer@example.com")
    assert later.status_code == 201
    assert later.json()["user"]["role"] == "viewer"


def test_admin_cannot_demote_self_or_remove_last_admin(client):
    token = bootstrap_admin(client)
    admin_headers = headers(token)
    user_id = client.get("/auth/me", headers=admin_headers).json()["id"]

    demote = client.patch(
        f"/admin/users/{user_id}", headers=admin_headers, json={"role": "viewer"}
    )
    assert demote.status_code == 400

    deactivate = client.patch(
        f"/admin/users/{user_id}", headers=admin_headers, json={"is_active": False}
    )
    assert deactivate.status_code == 400

    assert client.get("/auth/me", headers=admin_headers).json()["role"] == "admin"


def test_login_reports_safe_error_when_jwt_secret_is_missing(
    client, monkeypatch, caplog
):
    bootstrap_admin(client)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    safe_client = TestClient(main.app, raise_server_exceptions=False)

    with caplog.at_level(logging.ERROR, logger="insightai.auth"):
        response = safe_client.post(
            "/auth/login",
            json={"email": "admin@example.com", "password": PASSWORD},
        )

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/json")
    assert "temporarily unavailable" in response.json()["detail"].lower()
    assert "token_generation_failure" in caplog.text
    for leaked in ("JWT_SECRET_KEY", "32 characters", "pbkdf2"):
        assert leaked not in response.text


def test_env_file_loading_does_not_override_process_environment(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("INSIGHTAI_DIAGNOSTIC=value-from-file\n", encoding="utf-8")
    monkeypatch.delenv("INSIGHTAI_DIAGNOSTIC", raising=False)

    config.load_env_file([env_file])
    assert os.environ["INSIGHTAI_DIAGNOSTIC"] == "value-from-file"

    monkeypatch.setenv("INSIGHTAI_DIAGNOSTIC", "value-from-process")
    config.load_env_file([env_file])
    assert os.environ["INSIGHTAI_DIAGNOSTIC"] == "value-from-process"


def test_admin_can_recover_incompatible_password_hash(client, caplog):
    admin_token = bootstrap_admin(client)
    admin_headers = headers(admin_token)
    email = "recovery@example.com"

    created = client.post(
        "/admin/users",
        headers=admin_headers,
        json={
            "email": email,
            "full_name": "Recovery User",
            "password": PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 201
    user_id = created.json()["user"]["id"]

    incompatible_hash = "unsupported$1$00$00"
    connection = sqlite3.connect(os.environ["INSIGHTS_DB_PATH"])
    connection.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (incompatible_hash, user_id),
    )
    connection.commit()
    connection.close()

    assert not is_password_hash_supported(incompatible_hash)
    with caplog.at_level(logging.ERROR, logger="insightai.auth"):
        assert login(client, email).status_code == 401
    assert "unsupported_password_hash" in caplog.text
    assert incompatible_hash not in caplog.text

    status = client.get(
        f"/admin/users/{user_id}/password-status", headers=admin_headers
    )
    assert status.status_code == 200
    assert status.json()["password_hash_supported"] is False

    unconfirmed = client.post(
        f"/admin/users/{user_id}/reset-password",
        headers=admin_headers,
        json={
            "new_password": "RecoveryPass123!",
            "admin_password": PASSWORD,
            "confirm_reset": False,
        },
    )
    assert unconfirmed.status_code == 400

    wrong_admin_password = client.post(
        f"/admin/users/{user_id}/reset-password",
        headers=admin_headers,
        json={
            "new_password": "RecoveryPass123!",
            "admin_password": "WrongPass123!",
            "confirm_reset": True,
        },
    )
    assert wrong_admin_password.status_code == 403

    recovered = client.post(
        f"/admin/users/{user_id}/reset-password",
        headers=admin_headers,
        json={
            "new_password": "RecoveryPass123!",
            "admin_password": PASSWORD,
            "confirm_reset": True,
        },
    )
    assert recovered.status_code == 200

    relogin = login(client, email, "RecoveryPass123!")
    assert relogin.status_code == 200
    assert client.get(
        "/auth/me", headers=headers(relogin.json()["access_token"])
    ).status_code == 200
