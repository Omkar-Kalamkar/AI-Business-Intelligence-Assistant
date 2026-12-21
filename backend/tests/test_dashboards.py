import io

import pytest
from fastapi.testclient import TestClient

import auth
import auth_db
import insight_history
import main

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def isolated_dataset_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_STORAGE_DIR", str(tmp_path / "uploads"))


def upload_df(df):
    buffer = io.StringIO()
    df.to_csv(buffer, index=False)
    response = client.post(
        "/upload",
        files={"file": ("test.csv", buffer.getvalue(), "text/csv")},
    )
    assert response.status_code == 200
    return insight_history.list_insights(kind="upload_analysis")["items"][0]["id"]


def test_dashboard_crud_chart_data_filters_and_exports(normal_df):
    dataset_id = upload_df(normal_df)

    created = client.post(
        "/dashboards",
        json={
            "name": "Revenue Overview",
            "description": "Quarterly performance",
            "dataset_id": dataset_id,
        },
    )
    assert created.status_code == 201
    dashboard = created.json()
    dashboard_id = dashboard["id"]
    assert dashboard["name"] == "Revenue Overview"
    assert dashboard["charts"] == []

    listed = client.get("/dashboards")
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1

    filters = {
        "categories": [{"column": "Region", "values": ["North", "South"]}]
    }
    patched = client.patch(
        f"/dashboards/{dashboard_id}",
        json={"filters": filters, "layout": {"columns": 4}},
    )
    assert patched.status_code == 200
    assert patched.json()["filters"] == filters
    assert patched.json()["layout"] == {"columns": 4}

    chart = client.post(
        f"/dashboards/{dashboard_id}/charts",
        json={
            "chart_type": "bar",
            "title": "Sales by Product",
            "x_key": "Product",
            "y_key": "Sales",
            "aggregation": "sum",
            "width": 2,
        },
    )
    assert chart.status_code == 201
    chart_id = chart.json()["id"]
    assert chart.json()["position_index"] == 0

    kpi = client.post(
        f"/dashboards/{dashboard_id}/charts",
        json={
            "chart_type": "kpi",
            "title": "Total Sales",
            "y_key": "Sales",
            "aggregation": "sum",
        },
    )
    assert kpi.status_code == 201

    detail = client.get(f"/dashboards/{dashboard_id}")
    assert detail.status_code == 200
    assert len(detail.json()["charts"]) == 2

    data = client.get(f"/dashboards/{dashboard_id}/data")
    assert data.status_code == 200, data.text
    body = data.json()
    assert body["row_count"] < body["total_rows"]
    assert body["total_rows"] == len(normal_df)
    assert any(column["name"] == "Sales" for column in body["columns"])
    assert any(chart["chart_type"] == "bar" and chart["data"] for chart in body["charts"])
    kpi_chart = next(item for item in body["charts"] if item["chart_type"] == "kpi")
    assert kpi_chart["data"]["value"] > 0

    preview = client.post(
        "/dashboards/chart-preview",
        json={
            "dataset_id": dataset_id,
            "chart_type": "line",
            "x_key": "Region",
            "y_key": "Profit",
            "aggregation": "average",
            "filters": {"categories": [{"column": "Region", "values": ["North"]}]},
        },
    )
    assert preview.status_code == 200
    assert preview.json()["row_count"] < preview.json()["total_rows"]

    columns = client.get(f"/datasets/{dataset_id}/columns")
    assert columns.status_code == 200
    assert any(item["name"] == "Product" for item in columns.json()["columns"])
    assert columns.json()["suggested_kpis"]

    csv_export = client.get(f"/dashboards/{dashboard_id}/export?format=csv")
    assert csv_export.status_code == 200
    assert csv_export.headers["content-type"].startswith("text/csv")
    assert b"Sales by Product" in csv_export.content

    pdf_export = client.get(f"/dashboards/{dashboard_id}/export?format=pdf")
    assert pdf_export.status_code == 200
    assert pdf_export.content.startswith(b"%PDF")

    moved = client.put(
        f"/dashboards/{dashboard_id}/layout",
        json={"items": [{"id": chart_id, "position_index": 0, "width": 1, "height": 1}]},
    )
    assert moved.status_code == 200

    deleted_chart = client.delete(f"/dashboards/{dashboard_id}/charts/{chart_id}")
    assert deleted_chart.status_code == 200
    assert len(client.get(f"/dashboards/{dashboard_id}").json()["charts"]) == 1

    cleared = client.patch(f"/dashboards/{dashboard_id}", json={"clear_dataset": True})
    assert cleared.status_code == 200
    assert cleared.json()["dataset_id"] is None

    deleted = client.delete(f"/dashboards/{dashboard_id}")
    assert deleted.status_code == 200
    assert client.get(f"/dashboards/{dashboard_id}").status_code == 404


def test_dashboard_validation_and_viewer_permissions():
    created = client.post("/dashboards", json={"name": "Empty Dashboard"})
    assert created.status_code == 201
    dashboard_id = created.json()["id"]

    bad_chart = client.post(
        f"/dashboards/{dashboard_id}/charts",
        json={"chart_type": "heatmap", "title": "Unsupported"},
    )
    assert bad_chart.status_code == 400

    valid_chart = client.post(
        f"/dashboards/{dashboard_id}/charts",
        json={"chart_type": "bar", "title": "Sales", "x_key": "Region", "y_key": "Sales"},
    )
    assert valid_chart.status_code == 201

    data = client.get(f"/dashboards/{dashboard_id}/data")
    assert data.status_code == 200
    assert data.json()["charts"][0]["error"]

    def viewer():
        return {
            "id": 99,
            "email": "viewer@example.com",
            "full_name": "Viewer",
            "role": "viewer",
            "is_active": True,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }

    main.app.dependency_overrides[auth.get_current_user] = viewer
    try:
        assert client.post("/dashboards", json={"name": "Viewer Dashboard"}).status_code == 403
        assert client.get(f"/dashboards/{dashboard_id}").status_code == 404
        assert client.patch(f"/dashboards/{dashboard_id}", json={"name": "Nope"}).status_code == 403
    finally:
        main.app.dependency_overrides[auth.get_current_user] = lambda: {
            "id": 1,
            "email": "test@example.com",
            "full_name": "Test User",
            "role": "admin",
            "is_active": True,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }


def test_dashboard_sharing_permissions():
    auth_db.create_user("owner@example.com", "Owner", "StrongPass123!", "admin")
    viewer_user = auth_db.create_user(
        "viewer@example.com", "Viewer", "StrongPass123!", "viewer"
    )
    analyst_user = auth_db.create_user(
        "analyst@example.com", "Analyst", "StrongPass123!", "analyst"
    )

    created = client.post("/dashboards", json={"name": "Shared Dashboard"})
    assert created.status_code == 201
    dashboard_id = created.json()["id"]

    shared = client.post(
        f"/dashboards/{dashboard_id}/share",
        json={"email": "viewer@example.com", "permission": "view"},
    )
    assert shared.status_code == 200
    assert shared.json()["share"]["shared_with_email"] == "viewer@example.com"

    shared_editor = client.post(
        f"/dashboards/{dashboard_id}/share",
        json={"email": "analyst@example.com", "permission": "edit"},
    )
    assert shared_editor.status_code == 200

    shares = client.get(f"/dashboards/{dashboard_id}/shares")
    assert shares.status_code == 200
    assert len(shares.json()["items"]) == 2

    def as_user(user):
        return lambda: {
            "id": user["id"],
            "email": user["email"],
            "full_name": user["full_name"],
            "role": user["role"],
            "is_active": True,
            "created_at": user["created_at"],
            "updated_at": user["updated_at"],
        }

    main.app.dependency_overrides[auth.get_current_user] = as_user(viewer_user)
    try:
        assert client.get(f"/dashboards/{dashboard_id}").status_code == 200
        assert client.patch(f"/dashboards/{dashboard_id}", json={"name": "Nope"}).status_code == 403
        shared_with_me = client.get("/shared").json()
        assert any(item["id"] == dashboard_id for item in shared_with_me["dashboards"])
    finally:
        main.app.dependency_overrides[auth.get_current_user] = as_user(analyst_user)
    try:
        assert client.patch(f"/dashboards/{dashboard_id}", json={"name": "Edited"}).status_code == 200
    finally:
        main.app.dependency_overrides[auth.get_current_user] = lambda: {
            "id": 1,
            "email": "test@example.com",
            "full_name": "Test User",
            "role": "admin",
            "is_active": True,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }

    revoked = client.delete(f"/dashboards/{dashboard_id}/shares/{viewer_user['id']}")
    assert revoked.status_code == 200
    assert len(client.get(f"/dashboards/{dashboard_id}/shares").json()["items"]) == 1
