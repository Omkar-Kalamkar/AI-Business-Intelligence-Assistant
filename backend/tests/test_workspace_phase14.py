import pytest
from fastapi.testclient import TestClient

import main
import insight_history
import auth_db

PASSWORD = "StrongPass123!"


@pytest.fixture
def client():
    main.app.dependency_overrides.clear()
    return TestClient(main.app)


def register(email, name, password=PASSWORD):
    # direct via API for normal flow; first becomes admin
    pass


def bootstrap_admin(client):
    r = client.post("/auth/register", json={
        "email": "admin@example.com", "full_name": "Admin", "password": PASSWORD
    })
    assert r.status_code == 201
    login = client.post("/auth/login", json={"email": "admin@example.com", "password": PASSWORD})
    assert login.status_code == 200
    return login.json()["access_token"]


def create_user(client, admin_token, email, full_name, role):
    r = client.post("/admin/users", headers={"Authorization": f"Bearer {admin_token}"}, json={
        "email": email, "full_name": full_name, "password": PASSWORD, "role": role
    })
    assert r.status_code == 201
    login = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200
    return login.json()["access_token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def upload_csv(client, token, name="sales.csv"):
    content = (
        "Date,Product,Region,Sales,Profit,Quantity\n"
        "2024-01-01,Mobile,North,100,20,1\n"
        "2024-01-02,Laptop,South,200,40,2\n"
    ).encode("utf-8")
    r = client.post("/upload", headers=auth(token), files={"file": (name, content, "text/csv")})
    assert r.status_code == 200
    return r.json()


def test_personal_workspace_created_and_listed(client):
    admin_token = bootstrap_admin(client)
    r = client.get("/workspaces", headers=auth(admin_token))
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) >= 1
    assert any(w["kind"] == "personal" for w in items)


def test_cross_user_dataset_access_rejected(client):
    admin_token = bootstrap_admin(client)
    analyst_token = create_user(client, admin_token, "analyst@example.com", "Analyst", "analyst")
    # analyst uploads
    upload_csv(client, analyst_token, "a.csv")
    # admin has different workspace; admin cannot see analyst in-memory dataset by default
    r = client.post("/ask", headers=auth(admin_token), json={"question": "total sales"})
    assert r.status_code == 400
    # analyst can access own
    r = client.post("/ask", headers=auth(analyst_token), json={"question": "total sales"})
    assert r.status_code == 200

    # cross-workspace access: get analyst workspace id as admin, try to query with workspace_id as another user?
    admin_ws = client.get("/workspaces", headers=auth(admin_token)).json()["items"]
    analyst_ws = [w for w in admin_ws if w["owner_email"] == "analyst@example.com"][0]
    # analyst cannot pass admin workspace? admin owns admin ws; analyst not member -> 403
    my_admin_ws = [w for w in admin_ws if w["owner_email"] == "admin@example.com"][0]
    r = client.get(f"/history?workspace_id={my_admin_ws['id']}", headers=auth(analyst_token))
    assert r.status_code == 403


def test_cross_user_report_access_rejected_and_shared_allowed(client):
    admin_token = bootstrap_admin(client)
    analyst_token = create_user(client, admin_token, "analyst@example.com", "Analyst", "analyst")
    viewer_token = create_user(client, admin_token, "viewer@example.com", "Viewer", "viewer")

    upload_csv(client, analyst_token, "a.csv")
    report = client.post("/reports", headers=auth(analyst_token), json={"title": "R1"})
    assert report.status_code == 201
    report_id = report.json()["id"]

    # viewer cannot access
    assert client.get(f"/reports/{report_id}", headers=auth(viewer_token)).status_code == 404
    assert client.get(f"/reports/{report_id}/pdf", headers=auth(viewer_token)).status_code == 404
    assert client.delete(f"/reports/{report_id}", headers=auth(viewer_token)).status_code == 403 or client.delete(f"/reports/{report_id}", headers=auth(viewer_token)).status_code == 404

    # share with viewer
    share = client.post(f"/reports/{report_id}/share", headers=auth(analyst_token), json={"email": "viewer@example.com"})
    assert share.status_code == 200

    # viewer can read/download shared report
    assert client.get(f"/reports/{report_id}", headers=auth(viewer_token)).status_code == 200
    assert client.get(f"/reports/{report_id}/pdf", headers=auth(viewer_token)).status_code == 200
    # viewer cannot delete shared report
    assert client.delete(f"/reports/{report_id}", headers=auth(viewer_token)).status_code in (403, 404)

    # revoke
    revoke = client.delete(f"/reports/{report_id}/shares/3", headers=auth(analyst_token))
    assert revoke.status_code == 200
    assert client.get(f"/reports/{report_id}", headers=auth(viewer_token)).status_code == 404


def test_admin_can_manage_all_workspaces_and_view_activity(client):
    admin_token = bootstrap_admin(client)
    analyst_token = create_user(client, admin_token, "analyst@example.com", "Analyst", "analyst")
    upload_csv(client, analyst_token, "a.csv")
    client.post("/reports", headers=auth(analyst_token), json={"title": "R1"})

    ws = client.get("/workspaces", headers=auth(admin_token)).json()["items"]
    assert len(ws) >= 2
    analyst_ws = [w for w in ws if w.get("owner_email") == "analyst@example.com"][0]

    activity = client.get(f"/workspaces/{analyst_ws['id']}/activity", headers=auth(admin_token))
    assert activity.status_code == 200
    actions = [i["action"] for i in activity.json()["items"]]
    assert "dataset.uploaded" in actions
    assert "report.generated" in actions

    # non-admin cannot view other workspace activity
    assert client.get(f"/workspaces/{analyst_ws['id']}/activity", headers=auth(create_user(client, admin_token, "v2@example.com", "V2", "viewer"))).status_code == 403
