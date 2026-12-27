import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import auth
import main
import llm_chat
from chatbot_engine import answer_chatbot_question

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_STORAGE_DIR", str(tmp_path / "uploads"))


@pytest.fixture(autouse=True)
def mock_gemini_planner(monkeypatch):
    def fake_plan(df, question, history=None):
        q = (question or "").strip().lower()
        import re as _re
        if _re.search(r"\b(hello|hi|hey|help|thanks|thank you)\b", q) or "what can you do" in q:
            return {
                "answer": "I can help with questions about the selected dataset. Ask about totals, averages, trends, comparisons, or filters.",
                "intent": "chat",
                "table": None,
                "chart": None,
                "suggestions": [],
                "meta": {"columns_used": [], "filters": [], "calculation": "none (chat response)", "record_count": None},
            }
        result = answer_chatbot_question(df, question, history=history)
        if result.get("intent") in {"missing_columns", "help", "no_dataset", "empty"}:
            reason = result.get("answer") or "The question cannot be answered from this dataset."
            return {
                "answer": f"I don't know that from this dataset. {reason}",
                "intent": "unknown",
                "table": result.get("table"),
                "chart": result.get("chart"),
                "suggestions": result.get("suggestions") or [],
                "meta": {"columns_used": [], "filters": [], "calculation": "unknown (unsupported by dataset)", "record_count": int(len(df))},
            }
        result.setdefault("meta", {
            "columns_used": [],
            "filters": [],
            "calculation": "mocked-planner-pandas",
            "record_count": int(len(df)),
        })
        return result

    monkeypatch.setattr(main, "ask_with_llm_plan", fake_plan)


def upload_df(df, filename="data.csv", user=None):
    content = df.to_csv(index=False).encode("utf-8")
    kwargs = {"files": {"file": (filename, content, "text/csv")}}
    if user:
        main.app.dependency_overrides[auth.get_current_user] = lambda: user
    response = client.post("/upload", **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


def ask(question, dataset_id=None, history=None, user=None):
    if user:
        main.app.dependency_overrides[auth.get_current_user] = lambda: user
    payload = {"question": question, "history": history or []}
    if dataset_id is not None:
        payload["dataset_id"] = dataset_id
    return client.post("/chatbot/ask", json=payload)


def stored_dataset_id(filename):
    import insight_history
    items = insight_history.list_insights(kind="upload_analysis")["items"]
    return next(item["id"] for item in items if item["filename"] == filename)


def sales_df():
    return pd.DataFrame({
        "Order Date": ["2025-01-05", "2025-01-18", "2025-02-03", "2025-02-14", "2025-03-01", "2025-03-20"],
        "Product": ["Mobile", "Laptop", "Mobile", "Tablet", "Laptop", "Mobile"],
        "Region": ["North", "South", "North", "East", "South", "West"],
        "Revenue": [1000.0, 2500.0, 1200.0, 400.0, 3000.0, 1500.0],
        "Units": [2, 3, 2, 1, 4, 3],
    })


def employees_df():
    return pd.DataFrame({
        "Employee Name": ["A", "B", "C", "D", "E", "F"],
        "Department": ["Ops", "Ops", "IT", "IT", "Sales", "Sales"],
        "Salary": [50000, 55000, 80000, 90000, 65000, 70000],
        "Years": [2, 3, 5, 6, 1, 4],
    })


def inventory_df():
    return pd.DataFrame({
        "SKU": ["S1", "S2", "S3", "S4", "S5", "S6"],
        "Warehouse": ["Main", "Main", "Depot", "Depot", "Main", "Depot"],
        "Stock": [10, 12, 5, 8, None, 20],
        "Unit Cost": [3.5, 4.0, 2.0, 7.5, 5.0, 1.5],
    })


def finance_df():
    return pd.DataFrame({
        "Txn Date": ["2025-01-02", "2025-01-10", "2025-02-02", "2025-02-11", "2025-03-02", "2025-03-12"],
        "Account": ["Cash", "Card", "Cash", "Card", "Card", "Cash"],
        "Amount": [120.5, -45.0, 300.0, -90.0, 500.0, -30.0],
        "Fee": [1.0, 0.5, 2.0, 0.8, 3.0, 0.3],
    })


def orders_df():
    return pd.DataFrame({
        "Customer": ["C1", "C2", "C1", "C3", "C2", "C1"],
        "Order Date": ["2025-01-01", "2025-01-10", "2025-02-01", "2025-02-12", "2025-03-01", "2025-03-15"],
        "Order Value": [200, 350, 150, 900, 400, 250],
        "Items": [1, 2, 1, 5, 2, 1],
    })


@pytest.mark.parametrize("name,df", [
    ("sales", sales_df()),
    ("employees", employees_df()),
    ("inventory", inventory_df()),
    ("finance", finance_df()),
    ("orders", orders_df()),
])
def test_profile_dynamic_columns(name, df):
    upload_df(df, f"{name}.csv")
    dataset_id = stored_dataset_id(f"{name}.csv")
    response = client.get(f"/chatbot/profile?dataset_id={dataset_id}")
    assert response.status_code == 200
    body = response.json()
    profile = body["profile"]
    assert profile["row_count"] == len(df)
    assert profile["column_count"] == len(df.columns)
    assert set(profile["column_names"]) == set(df.columns)
    assert set(profile["numeric_columns"]) <= set(df.columns)
    assert profile["numeric_columns"]
    assert body["suggestions"]
    assert any("summary" in s.lower() for s in body["suggestions"])


@pytest.mark.parametrize("name,df", [
    ("sales", sales_df()),
    ("employees", employees_df()),
    ("inventory", inventory_df()),
    ("finance", finance_df()),
    ("orders", orders_df()),
])
def test_summary_and_numbers_are_grounded(name, df):
    upload_df(df, f"{name}.csv")
    dataset_id = stored_dataset_id(f"{name}.csv")

    summary = ask("Give me a complete summary of this dataset.", dataset_id)
    assert summary.status_code == 200
    body = summary.json()
    assert body["intent"] == "summary"
    assert str(len(df)) in body["answer"] or f"{len(df):,}" in body["answer"]
    assert body["table"] is not None

    numeric_col = next(
        c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
    )
    expected_total = pd.to_numeric(df[numeric_col], errors="coerce").sum()
    total = ask(f"What is the total of {numeric_col}?", dataset_id)
    assert total.status_code == 200
    assert f"{expected_total:,.0f}" in total.json()["answer"] or f"{expected_total:,.2f}" in total.json()["answer"]


def test_group_comparison_and_extremes():
    upload_df(sales_df(), "sales_group.csv")
    dataset_id = stored_dataset_id("sales_group.csv")

    best = ask("Which Product generated the highest Revenue?", dataset_id)
    assert best.status_code == 200
    body = best.json()
    assert "Laptop" in body["answer"]
    assert "5,500" in body["answer"]
    assert body["table"] is not None and body["chart"] is not None

    compare = ask("Compare North and South by Revenue", dataset_id)
    assert compare.status_code == 200
    assert "North" in compare.json()["answer"] and "South" in compare.json()["answer"]
    assert "5,500" in compare.json()["answer"]

    highest = ask("What is the highest value of Revenue?", dataset_id)
    assert "3,000" in highest.json()["answer"]


def test_date_trends_and_missing_values():
    upload_df(sales_df(), "sales_trend.csv")
    dataset_id = stored_dataset_id("sales_trend.csv")
    trend = ask("Show monthly trends of Revenue", dataset_id)
    assert trend.status_code == 200
    assert trend.json()["intent"] == "trend"
    assert trend.json()["chart"]["type"] == "line"
    assert len(trend.json()["table"]["rows"]) == 3

    upload_df(inventory_df(), "inventory_missing.csv")
    inv_id = stored_dataset_id("inventory_missing.csv")
    missing = ask("Find missing values", inv_id)
    assert missing.status_code == 200
    assert "Stock" in missing.json()["answer"]
    assert missing.json()["table"]["rows"][0]["missing_values"] == 1


def test_followup_and_clear_history_behavior():
    upload_df(employees_df(), "employees_follow.csv")
    dataset_id = stored_dataset_id("employees_follow.csv")
    first = ask("What is the average of Salary?", dataset_id)
    assert first.status_code == 200
    assert "68,333.33" in first.json()["answer"]
    history = [
        {"role": "user", "content": "What is the average of Salary?"},
        {"role": "assistant", "content": first.json()["answer"]},
    ]
    follow = ask("What is the total of that?", dataset_id, history=history)
    assert follow.status_code == 200
    assert "410,000" in follow.json()["answer"]


def test_missing_columns_and_invalid_question():
    upload_df(employees_df(), "employees_invalid.csv")
    dataset_id = stored_dataset_id("employees_invalid.csv")
    invalid = ask("What is the total profit by region for Q4?", dataset_id)
    assert invalid.status_code == 200
    answer = invalid.json()["answer"].lower()
    assert "no " in answer or "not" in answer or "cannot" in answer
    assert "410,000" not in answer

    nonsense = ask("blah blah xyzzy", dataset_id)
    assert nonsense.status_code == 200
    assert "I can answer questions" in nonsense.json()["answer"]


def test_dataset_switch_and_user_isolation():
    upload_df(sales_df(), "private_sales.csv")
    sales_id = stored_dataset_id("private_sales.csv")

    upload_df(employees_df(), "private_employees.csv")
    emp_id = stored_dataset_id("private_employees.csv")

    answer_emp = ask("total of Salary", emp_id)
    assert "410,000" in answer_emp.json()["answer"]
    assert answer_emp.json()["dataset_id"] == emp_id

    other_user = {
        "id": 999,
        "email": "other@example.com",
        "full_name": "Other User",
        "role": "viewer",
        "is_active": True,
    }
    denied = ask("total of Salary", sales_id, user=other_user)
    assert denied.status_code == 404
    denied_profile = client.get(
        f"/chatbot/profile?dataset_id={sales_id}",
    )
    assert denied_profile.status_code == 404


def test_auth_required_and_no_dataset():
    main.app.dependency_overrides.clear()
    r = client.post("/chatbot/ask", json={"question": "summary"})
    assert r.status_code == 401

    main.app.dependency_overrides[auth.get_current_user] = lambda: {
        "id": 1, "email": "t@e.com", "full_name": "T", "role": "viewer", "is_active": True
    }
    r = client.post("/chatbot/ask", json={"question": "summary"})
    assert r.status_code == 400
    assert "dataset" in r.json()["detail"].lower()
