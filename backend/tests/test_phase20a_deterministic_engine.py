import io

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import llm_chat
import main
from query_processor import answer_question_deterministic

client = TestClient(main.app)


def make_sales_df():
    return pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02", "2025-01-03", "2025-02-01", "2025-02-02",
                 "2025-02-03", "2025-01-04", "2025-02-04", "2025-01-05", "2025-02-05"],
        "Region": ["North", "South", "East", "West", "North",
                   "South", "East", "West", "North", "South"],
        "Sales": [100.0, 200.0, 300.0, 400.0, 500.0,
                  600.0, 700.0, 800.0, 900.0, 1000.0],
        "Profit": [10.0, 40.0, 60.0, 80.0, 50.0,
                   120.0, 140.0, 160.0, 180.0, 200.0],
        "Quantity": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    })


def upload_df(df, filename="phase20a.csv", test_client=None, headers=None):
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    target = test_client or client
    response = target.post(
        "/upload",
        headers=headers,
        files={"file": (filename, buf.getvalue(), "text/csv")},
    )
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def real_auth_client():
    saved = dict(main.app.dependency_overrides)
    main.app.dependency_overrides.clear()
    try:
        yield TestClient(main.app)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(saved)


@pytest.mark.parametrize("region,expected_total,expected_records", [
    ("North", 1500.0, 3),
    ("South", 1800.0, 3),
    ("East", 1000.0, 2),
    ("West", 1200.0, 2),
])
def test_region_filter_revenue_resolves_existing_category(region, expected_total, expected_records):
    result = answer_question_deterministic(make_sales_df(), f"total revenue in {region}")
    assert result["intent"] == "total"
    assert f"{expected_total:,.2f}" in result["answer"]
    assert result["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": region}]
    assert result["meta"]["columns_used"] == ["Sales", "Region"]
    assert result["meta"]["calculation"] == "sum(Sales)"
    assert result["meta"]["record_count"] == expected_records


@pytest.mark.parametrize("region,expected_total,expected_records", [
    ("North", 2200.0, 2),
    ("South", 5500.0, 2),
    ("East", 400.0, 1),
    ("West", 1500.0, 1),
])
def test_sales_dataset_region_filter_regression(region, expected_total, expected_records):
    df = pd.DataFrame({
        "Order Date": ["2025-01-05", "2025-01-18", "2025-02-03", "2025-02-14", "2025-03-01", "2025-03-20"],
        "Product": ["Mobile", "Laptop", "Mobile", "Tablet", "Laptop", "Mobile"],
        "Region": ["North", "South", "North", "East", "South", "West"],
        "Revenue": [1000.0, 2500.0, 1200.0, 400.0, 3000.0, 1500.0],
        "Units": [2, 3, 2, 1, 4, 3],
    })
    result = answer_question_deterministic(df, f"total revenue in {region}")
    assert result["intent"] == "total"
    assert f"{expected_total:,.2f}" in result["answer"]
    assert result["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": region}]
    assert result["meta"]["columns_used"] == ["Revenue", "Region"]
    assert result["meta"]["calculation"] == "sum(Revenue)"
    assert result["meta"]["record_count"] == expected_records


def test_region_filter_case_insensitive():
    result = answer_question_deterministic(make_sales_df(), "total revenue in wEsT")
    assert result["intent"] == "total"
    assert "1,200.00" in result["answer"]
    assert result["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": "West"}]


def test_unknown_category_does_not_guess():
    result = answer_question_deterministic(make_sales_df(), "total revenue in Atlantis")
    assert result["intent"] == "clarify"
    assert result["meta"]["filters"] == []
    assert "filter safely" in result["answer"].lower()


def test_sum_and_average_calculations():
    df = make_sales_df()
    total = answer_question_deterministic(df, "total revenue")
    assert total["intent"] == "total"
    assert "5,500" in total["answer"]
    assert total["meta"]["columns_used"] == ["Sales"]
    assert total["meta"]["calculation"] == "sum (pandas)"

    average = answer_question_deterministic(df, "average sales")
    assert average["intent"] == "average"
    assert "550" in average["answer"]
    assert average["meta"]["calculation"] == "mean (pandas)"

    profit = answer_question_deterministic(df, "total profit")
    assert profit["intent"] == "total"
    assert "1,040" in profit["answer"]
    assert profit["meta"]["columns_used"] == ["Profit"]


def test_minimum_and_maximum_calculations():
    df = make_sales_df()
    low = answer_question_deterministic(df, "lowest sales")
    assert low["intent"] == "extremes"
    assert "100" in low["answer"]
    assert "North" in low["answer"]

    high = answer_question_deterministic(df, "highest sales")
    assert high["intent"] == "extremes"
    assert "1,000" in high["answer"]
    assert "South" in high["answer"]


def test_record_count_and_filtered_count():
    df = make_sales_df()
    count = answer_question_deterministic(df, "how many records")
    assert count["intent"] == "record_count"
    assert "10 records" in count["answer"]
    assert count["meta"]["record_count"] == 10

    filtered = answer_question_deterministic(df, "how many records in West")
    assert filtered["intent"] == "count"
    assert "Count is 2" in filtered["answer"]
    assert filtered["meta"]["record_count"] == 2
    assert filtered["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": "West"}]


def test_group_by_total_and_average():
    df = make_sales_df()
    grouped = answer_question_deterministic(df, "total sales by region")
    assert grouped["intent"] == "group_comparison"
    assert grouped["table"]["columns"] == ["Region", "Sales"]
    assert {row["label"]: row["value"] for row in grouped["table"]["rows"]} == {
        "South": 1800.0, "North": 1500.0, "West": 1200.0, "East": 1000.0,
    }
    assert grouped["chart"]["type"] == "bar"

    averaged = answer_question_deterministic(df, "average sales by region")
    assert averaged["intent"] == "group_comparison"
    assert {row["label"]: row["value"] for row in averaged["table"]["rows"]} == {
        "West": 600.0, "South": 600.0, "North": 500.0, "East": 500.0,
    }


def test_top_and_bottom_group_comparison():
    result = answer_question_deterministic(make_sales_df(), "which region has the highest sales")
    assert result["intent"] == "group_comparison"
    assert "Top: South with 1,800" in result["answer"]
    assert "Bottom: East with 1,000" in result["answer"]


def test_filtered_average_min_max_and_sum():
    df = make_sales_df()
    avg = answer_question_deterministic(df, "average sales in West")
    assert avg["intent"] == "average"
    assert "600.00" in avg["answer"]
    assert avg["meta"]["calculation"] == "mean(Sales)"

    high = answer_question_deterministic(df, "highest profit in West")
    assert high["intent"] == "extremes"
    assert "160.00" in high["answer"]
    assert high["meta"]["calculation"] == "max(Profit)"

    low = answer_question_deterministic(df, "lowest sales in North")
    assert low["intent"] == "extremes"
    assert "100.00" in low["answer"]
    assert low["meta"]["calculation"] == "min(Sales)"


def test_monthly_trend_calculation():
    result = answer_question_deterministic(make_sales_df(), "show monthly sales trends")
    assert result["intent"] == "trend"
    assert result["chart"]["type"] == "line"
    assert result["chart"]["data"] == [
        {"label": "2025-01", "value": 2200.0},
        {"label": "2025-02", "value": 3300.0},
    ]


def test_missing_values_and_nan_handling():
    df = pd.DataFrame({
        "Region": ["North", "South", "East"],
        "Sales": [10.0, np.nan, 30.0],
        "Profit": [np.nan, np.nan, 5.0],
    })
    missing = answer_question_deterministic(df, "find missing values")
    assert missing["intent"] == "missing_values"
    assert "Found 3 missing values in 2 column(s)" in missing["answer"]
    assert {row["column"]: row["missing_values"] for row in missing["table"]["rows"]} == {
        "Sales": 1, "Profit": 2,
    }

    total = answer_question_deterministic(df, "total revenue")
    assert total["intent"] == "total"
    assert "40" in total["answer"]


def test_missing_columns_and_empty_dataset():
    missing = answer_question_deterministic(make_sales_df(), "total customer satisfaction")
    assert missing["intent"] == "missing_columns"
    assert "customer" in missing["answer"].lower()
    assert "Sales" in missing["answer"]

    empty = answer_question_deterministic(pd.DataFrame(), "total sales")
    assert empty["intent"] == "no_dataset"


def test_different_column_names():
    df = pd.DataFrame({
        "Order Date": ["2025-01-01", "2025-01-02", "2025-02-01", "2025-02-02"],
        "Territory": ["West", "West", "East", "East"],
        "Net Amount": [100.0, 300.0, 200.0, 400.0],
        "Units Sold": [1, 3, 2, 4],
    })
    west = answer_question_deterministic(df, "total revenue in West")
    assert west["intent"] == "total"
    assert "400.00" in west["answer"]
    assert west["meta"]["columns_used"] == ["Net Amount", "Territory"]
    assert west["meta"]["filters"] == [{"column": "Territory", "op": "eq", "value": "West"}]

    grouped = answer_question_deterministic(df, "total revenue by territory")
    assert grouped["intent"] == "group_comparison"
    assert {row["label"]: row["value"] for row in grouped["table"]["rows"]} == {
        "East": 600.0, "West": 400.0,
    }

    units = answer_question_deterministic(df, "total units in West")
    assert "4.00" in units["answer"]
    assert units["meta"]["columns_used"] == ["Units Sold", "Territory"]


def test_west_filter_via_both_endpoints_without_gemini(monkeypatch):
    upload_df(make_sales_df())

    def should_not_call_gemini(*a, **k):
        raise AssertionError("Gemini should not be called for a supported filter question")

    monkeypatch.setattr(main, "ask_with_llm_plan", should_not_call_gemini)
    for route in ["/ask", "/chatbot/ask"]:
        response = client.post(route, json={"question": "total revenue in West"})
        assert response.status_code == 200
        body = response.json()
        assert body["intent"] == "total"
        assert "1,200.00" in body["answer"]
        assert body["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": "West"}]
        assert body["meta"]["calculation"] == "sum(Sales)"
        assert body["meta"]["record_count"] == 2


@pytest.mark.parametrize("failure", [
    llm_chat.LLMChatError("GEMINI_API_KEY is not configured."),
    llm_chat.LLMChatError("Gemini request failed (timeout)."),
    TimeoutError("timed out"),
    llm_chat.LLMChatError("Model response was not valid JSON."),
    llm_chat.LLMChatError("Plan has no actionable operations."),
])
def test_gemini_failures_fall_back_deterministically(monkeypatch, failure):
    upload_df(make_sales_df())

    def boom(*a, **k):
        raise failure

    monkeypatch.setattr(main, "ask_with_llm_plan", boom)
    for route in ["/ask", "/chatbot/ask"]:
        response = client.post(route, json={"question": "total revenue in West"})
        assert response.status_code == 200
        body = response.json()
        assert body["intent"] == "total"
        assert "1,200.00" in body["answer"]
        assert body["meta"]["calculation"] == "sum(Sales)"


def test_deterministic_cannot_confidently_answer_and_unsupported_question(monkeypatch):
    upload_df(make_sales_df())

    def gemini_clarify(df, question, history=None):
        return {
            "answer": "Which metric should I use?",
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": [],
            "meta": {"columns_used": [], "filters": [], "calculation": "none (clarification needed)", "record_count": None},
        }

    monkeypatch.setattr(main, "ask_with_llm_plan", gemini_clarify)
    response = client.post("/ask", json={"question": "which one is best?"})
    assert response.status_code == 200
    assert response.json()["intent"] == "clarify"
    assert response.json()["answer"].endswith("?")

    def boom(*a, **k):
        raise llm_chat.LLMChatError("Gemini unavailable")

    monkeypatch.setattr(main, "ask_with_llm_plan", boom)
    for route in ["/ask", "/chatbot/ask"]:
        clarify = client.post(route, json={"question": "which one is best?"})
        assert clarify.status_code == 200
        assert clarify.json()["intent"] == "clarify"
        assert "could not answer that question from the available data" not in clarify.json()["answer"].lower()

        unsupported = client.post(route, json={"question": "what is customer satisfaction?"})
        assert unsupported.status_code == 200
        assert unsupported.json()["intent"] in {"missing_columns", "clarify", "unsupported", "unknown"}
        assert "could not answer that question from the available data" not in unsupported.json()["answer"].lower()


def test_api_auth_dataset_selection_and_workspace_isolation(real_auth_client):
    password = "StrongPass123!"
    assert real_auth_client.post("/auth/register", json={
        "email": "p20a-admin@example.com",
        "full_name": "Phase 20A Admin",
        "password": password,
        "role": "admin",
    }).status_code == 201
    admin_token = real_auth_client.post("/auth/login", json={
        "email": "p20a-admin@example.com",
        "password": password,
    }).json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    assert real_auth_client.post("/admin/users", headers=admin_headers, json={
        "email": "p20a-analyst@example.com",
        "full_name": "Phase 20A Analyst",
        "password": password,
        "role": "analyst",
    }).status_code == 201
    analyst_token = real_auth_client.post("/auth/login", json={
        "email": "p20a-analyst@example.com",
        "password": password,
    }).json()["access_token"]
    analyst_headers = {"Authorization": f"Bearer {analyst_token}"}

    assert real_auth_client.post("/ask", json={"question": "total revenue"}).status_code == 401
    assert real_auth_client.post("/chatbot/ask", json={"question": "total revenue"}).status_code == 401

    admin_df = make_sales_df()
    upload_df(admin_df, "admin.csv", real_auth_client, admin_headers)
    assert real_auth_client.post(
        "/ask", headers=admin_headers,
        json={"question": "total revenue in West"},
    ).json()["answer"] == "Total of 'Sales' for the requested filter is 1,200.00 (records: 2)."

    analyst_df = pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02"],
        "Region": ["West", "East"],
        "Sales": [7.0, 8.0],
        "Profit": [1.0, 2.0],
    })
    upload_df(analyst_df, "analyst.csv", real_auth_client, analyst_headers)

    admin_answer = real_auth_client.post(
        "/ask", headers=admin_headers, json={"question": "total revenue"},
    ).json()
    analyst_answer = real_auth_client.post(
        "/ask", headers=analyst_headers, json={"question": "total revenue"},
    ).json()
    assert "5,500" in admin_answer["answer"]
    assert "15" in analyst_answer["answer"]

    dataset_id = real_auth_client.get("/datasets", headers=admin_headers).json()["items"][0]["id"]
    owned = real_auth_client.post(
        "/chatbot/ask", headers=admin_headers,
        json={"question": "total revenue in West", "dataset_id": dataset_id},
    )
    assert owned.status_code == 200
    assert "1,200.00" in owned.json()["answer"]

    denied = real_auth_client.post(
        "/chatbot/ask", headers=analyst_headers,
        json={"question": "total revenue in West", "dataset_id": dataset_id},
    )
    assert denied.status_code == 404

    analyst_datasets = real_auth_client.get("/datasets", headers=analyst_headers).json()["items"]
    assert analyst_datasets
    own_dataset_id = analyst_datasets[0]["id"]
    selected = real_auth_client.post(
        "/chatbot/ask", headers=analyst_headers,
        json={"question": "total revenue", "dataset_id": own_dataset_id},
    )
    assert selected.status_code == 200
    assert "15" in selected.json()["answer"]
