import pytest
from fastapi.testclient import TestClient

import main

PASSWORD = "StrongPass123!"


@pytest.fixture
def client():
    main.app.dependency_overrides.clear()
    return TestClient(main.app)


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def bootstrap_admin(client):
    response = client.post(
        "/auth/register",
        json={
            "email": "admin@example.com",
            "full_name": "Admin",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 201
    login = client.post(
        "/auth/login",
        json={"email": "admin@example.com", "password": PASSWORD},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def create_user(client, admin_token, email, full_name, role):
    response = client.post(
        "/admin/users",
        headers=auth(admin_token),
        json={
            "email": email,
            "full_name": full_name,
            "password": PASSWORD,
            "role": role,
        },
    )
    assert response.status_code == 201
    return response.json()["user"], login(client, email)


def login(client, email):
    response = client.post(
        "/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def upload_csv(client, token, name="sales.csv"):
    content = (
        "Date,Product,Region,Sales,Profit,Quantity\n"
        "2024-01-01,Mobile,North,100,20,1\n"
        "2024-01-02,Laptop,South,200,40,2\n"
    ).encode("utf-8")
    response = client.post(
        "/upload",
        headers=auth(token),
        files={"file": (name, content, "text/csv")},
    )
    assert response.status_code == 200
    return response.json()


def first_dataset_id(client, token):
    response = client.get("/datasets", headers=auth(token))
    assert response.status_code == 200
    items = response.json()["items"]
    assert items, "expected at least one dataset"
    return items[0]["id"]


def test_dataset_listing_is_isolated_per_user(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )
    _, viewer_token = create_user(
        client, admin_token, "viewer@example.com", "Viewer", "viewer"
    )

    upload_csv(client, analyst_token, "analyst.csv")

    analyst_datasets = client.get("/datasets", headers=auth(analyst_token)).json()
    assert analyst_datasets["total"] == 1
    assert analyst_datasets["items"][0]["owner_id"] == 2
    assert analyst_datasets["items"][0]["owner_email"] == "analyst@example.com"

    # Admin has a separate personal workspace and does not see analyst data by default.
    assert client.get("/datasets", headers=auth(admin_token)).json()["items"] == []
    # Viewers see only resources shared with them.
    assert client.get("/datasets", headers=auth(viewer_token)).json()["items"] == []


def test_private_dataset_cannot_be_accessed_by_id(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )
    _, viewer_token = create_user(
        client, admin_token, "viewer@example.com", "Viewer", "viewer"
    )

    upload_csv(client, analyst_token)
    dataset_id = first_dataset_id(client, analyst_token)

    # Admin can access across workspaces.
    assert client.get(
        f"/datasets/{dataset_id}", headers=auth(admin_token)
    ).status_code == 200

    # A different, non-admin user cannot read or delete the private dataset.
    assert client.get(
        f"/datasets/{dataset_id}", headers=auth(viewer_token)
    ).status_code == 404
    assert client.delete(
        f"/datasets/{dataset_id}", headers=auth(viewer_token)
    ).status_code in (403, 404)

    # Changing the id in the URL does not leak access.
    assert client.get(
        f"/datasets/{dataset_id + 9999}", headers=auth(viewer_token)
    ).status_code == 404


def test_viewer_cannot_upload_or_delete_datasets(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )
    _, viewer_token = create_user(
        client, admin_token, "viewer@example.com", "Viewer", "viewer"
    )

    upload_csv(client, analyst_token)
    dataset_id = first_dataset_id(client, analyst_token)

    content = (
        "Date,Product,Region,Sales,Profit,Quantity\n"
        "2024-01-01,Mobile,North,100,20,1\n"
    ).encode("utf-8")
    upload = client.post(
        "/upload",
        headers=auth(viewer_token),
        files={"file": ("viewer.csv", content, "text/csv")},
    )
    assert upload.status_code == 403

    assert client.delete(
        f"/datasets/{dataset_id}", headers=auth(viewer_token)
    ).status_code == 403


def test_analyst_cannot_access_admin_endpoints(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )

    assert client.get(
        "/admin/users", headers=auth(analyst_token)
    ).status_code == 403
    assert client.post(
        "/admin/users",
        headers=auth(analyst_token),
        json={
            "email": "new@example.com",
            "full_name": "New",
            "password": PASSWORD,
            "role": "viewer",
        },
    ).status_code == 403


def test_shared_dataset_follows_permissions_and_can_be_revoked(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )
    viewer_user, viewer_token = create_user(
        client, admin_token, "viewer@example.com", "Viewer", "viewer"
    )

    upload_csv(client, analyst_token)
    dataset_id = first_dataset_id(client, analyst_token)

    share = client.post(
        f"/datasets/{dataset_id}/share",
        headers=auth(analyst_token),
        json={"email": "viewer@example.com", "permission": "view"},
    )
    assert share.status_code == 200
    assert share.json()["share"]["permission"] == "view"

    # Shared viewer can read but cannot delete.
    assert client.get(
        f"/datasets/{dataset_id}", headers=auth(viewer_token)
    ).status_code == 200
    assert client.delete(
        f"/datasets/{dataset_id}", headers=auth(viewer_token)
    ).status_code in (403, 404)

    # The resource appears in "Shared With Me".
    shared = client.get("/shared", headers=auth(viewer_token)).json()
    assert any(item["id"] == dataset_id for item in shared["datasets"])
    assert shared["datasets"][0]["permission"] == "view"

    # Owner can list and revoke the share.
    shares = client.get(
        f"/datasets/{dataset_id}/shares", headers=auth(analyst_token)
    ).json()["items"]
    assert any(item["shared_with_user_id"] == viewer_user["id"] for item in shares)

    revoked = client.delete(
        f"/datasets/{dataset_id}/shares/{viewer_user['id']}",
        headers=auth(analyst_token),
    )
    assert revoked.status_code == 200
    assert client.get(
        f"/datasets/{dataset_id}", headers=auth(viewer_token)
    ).status_code == 404


def test_edit_shared_dataset_can_be_deleted_by_recipient(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )
    _, editor_token = create_user(
        client, admin_token, "editor@example.com", "Editor", "analyst"
    )

    upload_csv(client, analyst_token)
    dataset_id = first_dataset_id(client, analyst_token)

    share = client.post(
        f"/datasets/{dataset_id}/share",
        headers=auth(analyst_token),
        json={"email": "editor@example.com", "permission": "edit"},
    )
    assert share.status_code == 200

    assert client.delete(
        f"/datasets/{dataset_id}", headers=auth(editor_token)
    ).status_code == 200
    assert client.get(
        f"/datasets/{dataset_id}", headers=auth(analyst_token)
    ).status_code == 404


def test_activity_records_sharing_and_deletion_without_secrets(client):
    admin_token = bootstrap_admin(client)
    _, analyst_token = create_user(
        client, admin_token, "analyst@example.com", "Analyst", "analyst"
    )
    create_user(client, admin_token, "viewer@example.com", "Viewer", "viewer")

    upload_csv(client, analyst_token)
    dataset_id = first_dataset_id(client, analyst_token)

    client.post(
        f"/datasets/{dataset_id}/share",
        headers=auth(analyst_token),
        json={"email": "viewer@example.com", "permission": "view"},
    )
    client.delete(f"/datasets/{dataset_id}", headers=auth(analyst_token))

    activity = client.get("/activity", headers=auth(analyst_token)).json()
    actions = [item["action"] for item in activity["items"]]
    assert "dataset.uploaded" in actions
    assert "dataset.shared" in actions
    assert "dataset.deleted" in actions

    serialized = str(activity)
    assert PASSWORD not in serialized
    assert "access_token" not in serialized
    assert "password_hash" not in serialized
