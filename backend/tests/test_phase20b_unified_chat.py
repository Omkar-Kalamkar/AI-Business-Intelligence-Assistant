import io
from contextlib import contextmanager

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import llm_chat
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
        "Date": ["2025-01-01", "2025-01-02", "2025-01-03", "2025-02-01",
                 "2025-02-02", "2025-02-03", "2025-01-04", "2025-02-04"],
        "Region": ["North", "South", "East", "West", "North", "South", "East", "West"],
        "Product": ["Mobile", "Laptop", "Mobile", "Laptop", "Tablet", "Mobile", "Laptop", "Tablet"],
        "Sales": [100.0, 200.0, 300.0, 400.0, 500.0, 600.0, 700.0, 800.0],
        "Profit": [10.0, 40.0, 60.0, 80.0, 50.0, 120.0, 140.0, 160.0],
        "Quantity": [1, 2, 3, 4, 5, 6, 7, 8],
    })


def make_alternate_df():
    return pd.DataFrame({
        "Date": ["2026-03-01", "2026-03-02"],
        "Region": ["North", "South"],
        "Sales": [10.0, 20.0],
        "Profit": [1.0, 2.0],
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


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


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
    return auth_headers(login.json()["access_token"])


def test_both_interfaces_return_equivalent_answers_and_standard_response():
    with real_auth() as c:
        headers = register_and_login(c, "p20b-parity@example.com", "admin")
        upload_csv(c, make_sales_df(), headers, "sales.csv")
        dataset_id = c.get("/datasets", headers=headers).json()["items"][0]["id"]

        questions = [
            "Give me a complete summary of this dataset.",
            "What is the total of Sales?",
            "What is the average of Profit?",
            "Which Region has the highest Sales?",
            "Compare the top and bottom Region by Sales.",
            "total Sales in North",
            "Show monthly trends for Sales.",
            "Find missing values.",
            "Give recommendations based on the findings.",
            "Which metric should I use?",
        ]

        for question in questions:
            payload = {"question": question, "dataset_id": dataset_id}
            full = c.post("/ask", headers=headers, json=payload)
            mini = c.post("/chatbot/ask", headers=headers, json=payload)
            assert full.status_code == 200, (question, full.text)
            assert mini.status_code == 200, (question, mini.text)
            a, b = full.json(), mini.json()

            for field in ("answer", "intent", "meta", "table", "chart", "suggestions",
                          "dataset_id", "filename", "error"):
                assert a[field] == b[field], (question, field, a[field], b[field])
            assert isinstance(a.get("conversation_id"), int)
            assert isinstance(b.get("conversation_id"), int)
            assert a["dataset_id"] == dataset_id
            assert a["filename"] == "sales.csv"
            assert isinstance(a["meta"], dict)
            assert "calculation" in a["meta"]

        total = c.post("/ask", headers=headers, json={
            "question": "What is the total of Sales?", "dataset_id": dataset_id,
        }).json()
        assert total["answer"] == "Total of 'Sales' is 3,600 across 8 valid records."
        assert total["intent"] == "total"

        grouped = c.post("/ask", headers=headers, json={
            "question": "Which Region has the highest Sales?", "dataset_id": dataset_id,
        }).json()
        assert grouped["table"]["columns"] == ["Region", "Sales"]
        assert grouped["chart"]["type"] == "bar"
        assert grouped["table"]["rows"][0] == {"label": "West", "value": 1200.0}

        trend = c.post("/ask", headers=headers, json={
            "question": "Show monthly trends for Sales.", "dataset_id": dataset_id,
        }).json()
        assert trend["chart"]["type"] == "line"
        assert trend["table"]["rows"] == [
            {"label": "2025-01", "value": 1300.0},
            {"label": "2025-02", "value": 2300.0},
        ]


def test_dataset_switching_updates_context_for_both_interfaces():
    with real_auth() as c:
        headers = register_and_login(c, "p20b-switch@example.com", "admin")
        upload_csv(c, make_sales_df(), headers, "sales.csv")
        upload_csv(c, make_alternate_df(), headers, "alternate.csv")
        datasets = c.get("/datasets", headers=headers).json()["items"]
        first = next(item for item in datasets if item["filename"] == "sales.csv")
        second = next(item for item in datasets if item["filename"] == "alternate.csv")

        for route in ("/ask", "/chatbot/ask"):
            first_answer = c.post(route, headers=headers, json={
                "question": "What is the total of Sales?", "dataset_id": first["id"],
            }).json()
            second_answer = c.post(route, headers=headers, json={
                "question": "What is the total of Sales?", "dataset_id": second["id"],
            }).json()
            assert "3,600" in first_answer["answer"]
            assert "30" in second_answer["answer"]
            assert first_answer["dataset_id"] == first["id"]
            assert second_answer["dataset_id"] == second["id"]
            assert first_answer["filename"] == "sales.csv"
            assert second_answer["filename"] == "alternate.csv"
            assert first_answer["meta"]["record_count"] == 8
            assert second_answer["meta"]["record_count"] == 2

        profile_first = c.get("/chatbot/profile", headers=headers,
                              params={"dataset_id": first["id"]}).json()
        profile_second = c.get("/chatbot/profile", headers=headers,
                               params={"dataset_id": second["id"]}).json()
        assert profile_first["profile"]["row_count"] == 8
        assert profile_second["profile"]["row_count"] == 2


def test_admin_analyst_and_viewer_permissions():
    with real_auth() as c:
        admin = register_and_login(c, "p20b-admin@example.com", "admin")
        analyst = register_and_login(c, "p20b-analyst@example.com", "analyst", admin)
        viewer = register_and_login(c, "p20b-viewer@example.com", "viewer", admin)

        upload_csv(c, make_sales_df(), admin, "admin-private.csv")
        admin_id = c.get("/datasets", headers=admin).json()["items"][0]["id"]

        upload_csv(c, make_alternate_df(), analyst, "analyst-private.csv")
        analyst_id = c.get("/datasets", headers=analyst).json()["items"][0]["id"]

        for route in ("/ask", "/chatbot/ask"):
            assert c.post(route, headers=admin, json={
                "question": "What is the total of Sales?", "dataset_id": admin_id,
            }).status_code == 200
            assert c.post(route, headers=admin, json={
                "question": "What is the total of Sales?", "dataset_id": analyst_id,
            }).status_code == 200
            assert c.post(route, headers=analyst, json={
                "question": "What is the total of Sales?", "dataset_id": analyst_id,
            }).status_code == 200
            assert c.post(route, headers=analyst, json={
                "question": "What is the total of Sales?", "dataset_id": admin_id,
            }).status_code == 404
            assert c.post(route, headers=viewer, json={
                "question": "What is the total of Sales?", "dataset_id": admin_id,
            }).status_code == 404
            assert c.post(route, headers=viewer, json={
                "question": "What is the total of Sales?", "dataset_id": analyst_id,
            }).status_code == 404
            denied_profile = c.get("/chatbot/profile", headers=viewer,
                                   params={"dataset_id": admin_id})
            assert denied_profile.status_code == 404
            assert c.post(route, json={"question": "total sales"}).status_code == 401

        shared = c.post(f"/datasets/{admin_id}/share", headers=admin, json={
            "email": "p20b-viewer@example.com", "permission": "view",
        })
        assert shared.status_code == 200
        for route in ("/ask", "/chatbot/ask"):
            allowed = c.post(route, headers=viewer, json={
                "question": "What is the total of Sales?", "dataset_id": admin_id,
            })
            assert allowed.status_code == 200
            assert "3,600" in allowed.json()["answer"]
            assert allowed.json()["dataset_id"] == admin_id
        assert c.get("/chatbot/profile", headers=viewer,
                     params={"dataset_id": admin_id}).status_code == 200

        viewer_id = c.get("/auth/me", headers=viewer).json()["id"]
        revoked = c.delete(f"/datasets/{admin_id}/shares/{viewer_id}", headers=admin)
        assert revoked.status_code == 200
        assert c.post("/ask", headers=viewer, json={
            "question": "What is the total of Sales?", "dataset_id": admin_id,
        }).status_code == 404

        c.post(f"/datasets/{admin_id}/share", headers=admin, json={
            "email": "p20b-analyst@example.com", "permission": "view",
        })
        assert c.post("/ask", headers=analyst, json={
            "question": "What is the total of Sales?", "dataset_id": admin_id,
        }).status_code == 200


def test_error_handling_and_llm_fallback_consistency(monkeypatch):
    with real_auth() as c:
        admin = register_and_login(c, "p20b-errors@example.com", "admin")
        headers = register_and_login(c, "p20b-errors-analyst@example.com", "analyst", admin)
        empty_headers = register_and_login(c, "p20b-empty@example.com", "viewer", admin)
        for route in ("/ask", "/chatbot/ask"):
            assert c.post(route, headers=empty_headers,
                          json={"question": "total sales"}).status_code == 400
        upload_csv(c, make_sales_df(), headers, "sales.csv")
        dataset_id = c.get("/datasets", headers=headers).json()["items"][0]["id"]

        for route in ("/ask", "/chatbot/ask"):
            missing = c.post(route, headers=headers,
                             json={"question": "total sales", "dataset_id": 999999})
            assert missing.status_code == 404

        def boom(*args, **kwargs):
            raise llm_chat.LLMChatError("Gemini unavailable")

        monkeypatch.setattr(main, "ask_with_llm_plan", boom)
        for route in ("/ask", "/chatbot/ask"):
            fallback = c.post(route, headers=headers, json={
                "question": "What is the total of Sales?", "dataset_id": dataset_id,
            })
            assert fallback.status_code == 200
            assert "3,600" in fallback.json()["answer"]
            assert fallback.json()["intent"] == "total"

            unsupported = c.post(route, headers=headers, json={
                "question": "what is customer satisfaction?", "dataset_id": dataset_id,
            })
            assert unsupported.status_code == 200
            assert unsupported.json()["intent"] in {"missing_columns", "clarify", "unsupported", "unknown"}
            assert unsupported.json()["error"] is None

        def gemini_unknown(df, question, history=None):
            return {
                "answer": "I don't know that from this dataset. No satisfaction column exists.",
                "intent": "unknown",
                "meta": {"columns_used": [], "filters": [],
                         "calculation": "unknown (unsupported by dataset)", "record_count": None},
            }

        monkeypatch.setattr(main, "ask_with_llm_plan", gemini_unknown)
        for route in ("/ask", "/chatbot/ask"):
            unknown = c.post(route, headers=headers, json={
                "question": "which one is best?", "dataset_id": dataset_id,
            })
            assert unknown.status_code == 200
            assert unknown.json()["intent"] == "unknown"
            assert unknown.json()["answer"].startswith("I don't know that from this dataset")
