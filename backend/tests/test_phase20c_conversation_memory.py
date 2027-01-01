import io
from contextlib import contextmanager

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture(autouse=True)
def isolated_dataset_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_STORAGE_DIR", str(tmp_path / "uploads"))


@contextmanager
def real_auth():
    saved = dict(main.app.dependency_overrides)
    main.app.dependency_overrides.clear()
    try:
        yield TestClient(main.app)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(saved)


def make_sales_df():
    return pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02", "2025-01-03", "2025-02-01"],
        "Region": ["North", "South", "East", "West"],
        "Product": ["Mobile", "Laptop", "Mobile", "Laptop"],
        "Sales": [100.0, 200.0, 300.0, 400.0],
        "Profit": [10.0, 40.0, 60.0, 80.0],
    })


def make_other_df():
    return pd.DataFrame({
        "Date": ["2025-01-01"],
        "Region": ["North"],
        "Revenue": [999.0],
        "Profit": [9.0],
    })


def upload_csv(test_client, df, headers, filename="data.csv"):
    buffer = io.StringIO()
    df.to_csv(buffer, index=False)
    response = test_client.post(
        "/upload",
        headers=headers,
        files={"file": (filename, buffer.getvalue(), "text/csv")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def register_and_login(test_client, email, role, admin_headers=None, password="StrongPass123!"):
    created = test_client.post("/auth/register", json={
        "email": email,
        "full_name": email.split("@")[0],
        "password": password,
        "role": "viewer",
    })
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    if user["role"] != role:
        assert admin_headers is not None
        promoted = test_client.patch(
            f"/admin/users/{user['id']}",
            headers=admin_headers,
            json={"role": role},
        )
        assert promoted.status_code == 200, promoted.text
    login = test_client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_follow_up_resolution_and_conversation_history():
    with real_auth() as c:
        headers = register_and_login(c, "p20c-followup@example.com", "admin")
        upload_csv(c, make_sales_df(), headers, "sales.csv")
        dataset_id = c.get("/datasets", headers=headers).json()["items"][0]["id"]

        r1 = c.post("/chatbot/ask", headers=headers, json={"question": "Show total sales.", "dataset_id": dataset_id})
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert ("1,000" in b1["answer"] or "1000" in b1["answer"])
        conv_id = b1["conversation_id"]
        assert isinstance(conv_id, int)

        r2 = c.post("/chatbot/ask", headers=headers, json={"question": "Which region generated the highest sales?", "dataset_id": dataset_id, "conversation_id": conv_id})
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        assert b2["conversation_id"] == conv_id
        assert "West" in b2["answer"]

        r3 = c.post("/chatbot/ask", headers=headers, json={"question": "Show its profit.", "dataset_id": dataset_id, "conversation_id": conv_id})
        assert r3.status_code == 200, r3.text
        b3 = r3.json()
        assert b3["conversation_id"] == conv_id
        assert "80" in b3["answer"]

        hist = c.get(f"/conversations/{conv_id}", headers=headers)
        assert hist.status_code == 200
        data = hist.json()
        assert data["id"] == conv_id
        assert data["dataset_id"] == dataset_id
        assert len(data["messages"]) >= 6


def test_ambiguous_follow_up_asks_for_clarification():
    with real_auth() as c:
        headers = register_and_login(c, "p20c-ambiguous@example.com", "admin")
        upload_csv(c, make_sales_df(), headers, "sales.csv")
        dataset_id = c.get("/datasets", headers=headers).json()["items"][0]["id"]
        r1 = c.post("/chatbot/ask", headers=headers, json={"question": "Show total sales.", "dataset_id": dataset_id})
        conv_id = r1.json()["conversation_id"]
        r2 = c.post("/chatbot/ask", headers=headers, json={"question": "Show it.", "dataset_id": dataset_id, "conversation_id": conv_id})
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["intent"] == "clarify"
        assert ("specify" in b2["answer"].lower() or "which" in b2["answer"].lower())


def test_dataset_switch_context_is_isolated():
    with real_auth() as c:
        headers = register_and_login(c, "p20c-switch@example.com", "admin")
        upload_csv(c, make_sales_df(), headers, "sales.csv")
        upload_csv(c, make_other_df(), headers, "other.csv")
        datasets = c.get("/datasets", headers=headers).json()["items"]
        sales = next(d for d in datasets if d["filename"] == "sales.csv")
        other = next(d for d in datasets if d["filename"] == "other.csv")
        r1 = c.post("/chatbot/ask", headers=headers, json={"question": "What is the total of Sales?", "dataset_id": sales["id"]})
        b1 = r1.json()
        conv_id = b1["conversation_id"]
        assert "1,000" in b1["answer"]
        r2 = c.post("/chatbot/ask", headers=headers, json={"question": "What is the total of Revenue?", "dataset_id": other["id"], "conversation_id": conv_id})
        b2 = r2.json()
        assert b2["dataset_id"] == other["id"]
        assert b2["conversation_id"] != conv_id
        assert "999" in b2["answer"]


def test_conversation_user_isolation_and_new_chat():
    with real_auth() as c:
        admin = register_and_login(c, "p20c-admin@example.com", "admin")
        analyst = register_and_login(c, "p20c-analyst@example.com", "analyst", admin_headers=admin)
        upload_csv(c, make_sales_df(), admin, "sales.csv")
        dataset_id = c.get("/datasets", headers=admin).json()["items"][0]["id"]
        r1 = c.post("/chatbot/ask", headers=admin, json={"question": "What is the total of Sales?", "dataset_id": dataset_id})
        conv_id = r1.json()["conversation_id"]
        denied = c.get(f"/conversations/{conv_id}", headers=analyst)
        assert denied.status_code == 404
        listing = c.get("/conversations", headers=analyst)
        assert listing.status_code == 200
        assert all(item["id"] != conv_id for item in listing.json()["items"])
        new_conv = c.post("/conversations", headers=admin, params={"dataset_id": dataset_id})
        assert new_conv.status_code == 200
        assert new_conv.json()["id"] != conv_id
