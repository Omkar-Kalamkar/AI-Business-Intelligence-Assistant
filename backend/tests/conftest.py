import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "INSIGHTS_DB_PATH", str(tmp_path / "test_insights.db")
    )
    monkeypatch.setenv(
        "JWT_SECRET_KEY", "test-secret-key-at-least-32-characters-long"
    )
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    yield


@pytest.fixture(autouse=True)
def reset_app_state(monkeypatch):
    import auth
    import main
    from chatbot_engine import answer_chatbot_question

    main.reset_dataset_states()
    main.app.dependency_overrides[auth.get_current_user] = lambda: {
        "id": 1,
        "email": "test@example.com",
        "full_name": "Test User",
        "role": "admin",
        "is_active": True,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }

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
    yield
    main.app.dependency_overrides.clear()


def make_normal_df(rows=240, seed=42):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-01-01", periods=rows, freq="D")

    return pd.DataFrame({
        "Date": dates,
        "Product": rng.choice(["Mobile", "Laptop", "Tablet"], rows),
        "Region": rng.choice(["North", "South", "East", "West"], rows),
        "Sales": rng.uniform(800, 1200, rows).round(2),
        "Profit": rng.uniform(80, 200, rows).round(2),
        "Quantity": rng.integers(1, 6, rows),
    })


@pytest.fixture
def normal_df():
    return make_normal_df()


@pytest.fixture
def anomaly_df():
    df = make_normal_df()
    df.loc[50, "Sales"] = 90000.0
    df.loc[120, "Sales"] = -5000.0
    df.loc[120, "Quantity"] = 9999
    return df


@pytest.fixture
def missing_df():
    df = make_normal_df(rows=120)
    df["Sales"] = df["Sales"].astype(object)
    df.loc[5, "Sales"] = np.nan
    df.loc[10, "Profit"] = np.nan
    df.loc[15, "Quantity"] = np.nan
    df.loc[20, "Sales"] = "not-a-number"
    df.loc[21, "Sales"] = "abc"
    return df


@pytest.fixture
def monthly_df():
    rows = []
    months = pd.date_range("2022-01-01", periods=36, freq="MS")

    for month in months:
        total = 10000
        if month == pd.Timestamp("2024-06-01"):
            total = 60000
        elif month == pd.Timestamp("2024-10-01"):
            total = 1000

        for day in (1, 8, 15, 22):
            rows.append({
                "Date": month + pd.Timedelta(days=day - 1),
                "Product": "Mobile" if day <= 15 else "Laptop",
                "Region": "North" if day <= 15 else "South",
                "Sales": total / 4,
                "Profit": total / 4 * 0.15,
                "Quantity": 2,
            })

    return pd.DataFrame(rows)
