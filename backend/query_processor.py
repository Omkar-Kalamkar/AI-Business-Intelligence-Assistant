"""Deterministic-first query processor for Business AI.

Uses pandas-only calculations over the active dataset. No LLM, no eval/exec.
"""
from __future__ import annotations

import re

import pandas as pd

from chatbot_engine import (
    answer_chatbot_question,
    profile_dataset,
    suggest_questions,
    _choose_metric,
    _mentioned_column,
    _normalize,
)


SUPPORTED_INTENTS = {
    "summary", "missing_values", "duplicates", "relationships", "unusual_patterns",
    "trend", "comparison", "recommendations", "findings", "group_comparison",
    "extremes", "average", "total", "record_count", "count", "existing_engine",
}


def _meta(columns_used=None, filters=None, calculation=None, record_count=None):
    return {
        "columns_used": [str(c) for c in (columns_used or [])],
        "filters": filters or [],
        "calculation": str(calculation or "deterministic_pandas"),
        "record_count": record_count,
    }


def _is_greeting(question: str) -> bool:
    q = _normalize(question)
    if not q:
        return False
    return bool(re.search(r"\b(hello|hi|hey|thanks|thank you|good morning|good afternoon|good evening)\b", q)) or \
        "what can you do" in q or "how can you help" in q or q in {"help", "start"}


_GENERIC_METRIC_NAMES = {
    "profit", "sale", "sales", "revenue", "amount", "cost", "price", "income",
    "value", "quantity", "qty", "unit", "units", "count", "number", "margin",
    "discount", "fee", "salary", "stock",
}

_MONEY_TERMS = {"sale", "sales", "revenue", "profit", "amount", "cost", "price", "income", "margin", "discount", "fee", "salary", "value"}
_QTY_TERMS = {"quantity", "qty", "unit", "units", "stock", "count", "number"}

_DIMENSION_TERMS = {
    "region", "category", "product", "customer", "employee", "department",
    "warehouse", "account", "order", "month", "year", "date", "day", "week",
    "country", "city", "store", "team", "group", "segment", "channel", "brand",
}


def _question_has_grounding(question, df, profile):
    q = _normalize(question)
    for col in (profile.get("column_names") or []):
        if _mentioned_column([col], question) == col:
            return True
    if any(re.search(r"\b" + re.escape(t) + r"s?\b", q) for t in (_GENERIC_METRIC_NAMES | _DIMENSION_TERMS)):
        return True
    for col in (profile.get("categorical_columns") or []):
        try:
            for v in df[col].dropna().astype(str).unique().tolist()[:500]:
                nv = _normalize(v)
                if len(nv) >= 2 and re.search(r"\b" + re.escape(nv) + r"\b", q):
                    return True
        except Exception:
            continue
    return False


_METRIC_PREFERENCES = {
    "revenue": (
        ("revenue", "sale", "sales", "amount", "income", "gmv", "turnover", "total"),
        ("profit", "margin", "cost", "price", "discount", "quantity", "qty", "unit", "units", "stock"),
    ),
    "sales": (
        ("sale", "sales", "revenue", "amount", "gmv", "turnover"),
        ("profit", "margin", "quantity", "qty", "unit", "units", "stock"),
    ),
    "sale": (
        ("sale", "sales", "revenue", "amount", "gmv", "turnover"),
        ("profit", "margin", "quantity", "qty", "unit", "units", "stock"),
    ),
    "profit": (
        ("profit", "margin"),
        ("revenue", "sale", "sales", "quantity", "qty", "unit", "units", "stock", "cost", "price"),
    ),
    "margin": (
        ("margin", "profit"),
        ("quantity", "qty", "unit", "units", "stock"),
    ),
    "quantity": (
        ("qty", "quantity", "unit", "units", "stock", "volume"),
        ("profit", "margin", "revenue", "sale", "sales", "price", "cost"),
    ),
    "qty": (
        ("qty", "quantity", "unit", "units", "stock", "volume"),
        ("profit", "margin", "revenue", "sale", "sales", "price", "cost"),
    ),
    "unit": (
        ("unit", "units", "qty", "quantity", "stock", "volume"),
        ("profit", "margin", "revenue", "sale", "sales", "price", "cost"),
    ),
    "cost": (
        ("cost", "price", "expense"),
        ("profit", "margin", "revenue", "sale", "sales"),
    ),
    "price": (
        ("price", "cost"),
        ("quantity", "qty", "unit", "units", "stock"),
    ),
    "amount": (
        ("amount", "revenue", "sale", "sales", "value", "total"),
        ("quantity", "qty", "unit", "units", "stock"),
    ),
    "income": (
        ("income", "revenue", "sale", "sales", "amount"),
        ("profit", "cost", "quantity", "qty", "unit", "units", "stock"),
    ),
    "salary": (("salary", "wage", "pay"), ()),
    "stock": (("stock", "inventory", "quantity", "qty"), ()),
}


def _infer_metric_from_question(question: str, profile: dict) -> str | None:
    numeric = profile.get("numeric_columns") or []
    if not numeric:
        return None
    direct = _mentioned_column(numeric, question)
    if direct:
        return direct
    q = _normalize(question)
    wants_money = any(re.search(r"\b" + re.escape(t) + r"s?\b", q) for t in _MONEY_TERMS)
    wants_qty = any(re.search(r"\b" + re.escape(t) + r"s?\b", q) for t in _QTY_TERMS)
    wanted_terms = [
        term for term in _METRIC_PREFERENCES
        if re.search(r"\b" + re.escape(term) + r"s?\b", q)
    ]

    def score(col):
        name = _normalize(col)
        s = 0
        for term in wanted_terms:
            preferred, avoided = _METRIC_PREFERENCES[term]
            if any(t in name for t in preferred):
                s += 8
            if any(t in name for t in avoided):
                s -= 6
        if wants_money and any(t in name for t in ["revenue", "sale", "sales", "amount", "profit", "price", "cost", "income", "total", "value", "gmv"]):
            s += 3
        if wants_qty and any(t in name for t in ["qty", "quantity", "unit", "units", "count", "stock", "volume", "number"]):
            s += 3
        if wants_money and not wants_qty and any(t in name for t in ["qty", "quantity", "unit", "units", "count", "stock"]):
            s -= 2
        return s

    scored = [(score(c), i, c) for i, c in enumerate(numeric)]
    scored.sort(reverse=True)
    if scored and scored[0][0] > 0:
        top = [c for s, _, c in scored if s == scored[0][0]]
        if len(top) == 1:
            return top[0]
    if len(numeric) == 1:
        return numeric[0]
    if wants_money:
        money_cols = [c for c in numeric if any(t in _normalize(c) for t in ["revenue", "sale", "sales", "amount", "profit", "price", "cost", "income", "total", "value"])]
        if len(money_cols) == 1:
            return money_cols[0]
    return None


def _mentions_missing_field(question: str, profile: dict) -> str | None:
    """Return a missing-field message if question names a field not in dataset."""
    q = _normalize(question)
    columns_norm = " ".join(_normalize(c) for c in (profile.get("column_names") or []))
    available = set(re.findall(r"[a-z0-9]+", columns_norm))
    has_date = bool(profile.get("date_columns"))
    numeric = profile.get("numeric_columns") or []
    missing = []
    for term in sorted({
        "profit", "region", "revenue", "sale", "sales", "customer", "product", "quantity",
        "cost", "price", "employee", "salary", "stock", "inventory", "discount",
        "margin", "order", "warehouse", "account", "fee", "amount", "department",
    }):
        if not re.search(r"\b" + re.escape(term) + r"s?\b", q):
            continue
        if term in available or (term + "s") in available or (term[:-1] if term.endswith('s') else term) in available:
            continue
        if any(term in tok or tok in term for tok in available if len(tok) >= 3 and len(term) >= 3):
            continue
        if term in {"date", "month", "year"} and has_date:
            continue
        # Generic metric names can be mapped to an actual numeric column dynamically.
        if term in _GENERIC_METRIC_NAMES and (_infer_metric_from_question(question, profile) or numeric):
            continue
        missing.append(term.rstrip("s"))
    if not missing:
        return None
    uniq = list(dict.fromkeys(missing))
    return (
        "Requested field(s) " + ", ".join(uniq) +
        " were not found in this dataset. Available columns: " +
        ", ".join(profile.get("column_names") or []) +
        ". I can only answer using columns that exist in the uploaded data."
    )


def _clarification(question: str, profile: dict) -> dict:
    cols = profile.get("column_names") or []
    numeric = profile.get("numeric_columns") or []
    q = _normalize(question)
    has_agg = any(w in q for w in ["average", "mean", "total", "sum", "highest", "lowest", "max", "min", "top", "bottom"])

    missing_msg = _mentions_missing_field(question, profile)
    if missing_msg:
        return {
            "answer": missing_msg,
            "intent": "missing_columns",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[], calculation="unsupported (missing requested columns)", record_count=profile.get("row_count")),
        }

    if has_agg and not _infer_metric_from_question(question, profile) and len(numeric) > 1:
        # only clarify when we truly cannot infer which numeric column
        # but don't clarify if the question names no metric-like term at all and engine can pick default
        mentions_metric_term = any(re.search(r"\b" + re.escape(t) + r"s?\b", q) for t in _GENERIC_METRIC_NAMES)
        if mentions_metric_term:
            return {
                "answer": f"Which numeric column should I use? Available numeric columns: {', '.join(numeric[:8])}.",
                "intent": "clarify",
                "table": None,
                "chart": None,
                "suggestions": [f"What is the total of {numeric[0]}?", f"What is the average of {numeric[min(1, len(numeric)-1)]}?"],
                "meta": _meta(columns_used=[], calculation="none (clarification needed)", record_count=profile.get("row_count")),
            }
    if has_agg and not numeric:
        return {
            "answer": "I can't calculate that because no numeric columns were detected. Available columns: " + ", ".join(cols) + ".",
            "intent": "unsupported",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[], calculation="unsupported (no numeric columns)", record_count=profile.get("row_count")),
        }
    return {}


def _enrich_meta(result: dict, df: pd.DataFrame, question: str, profile: dict) -> dict:
    meta = result.get("meta") or {}
    # Keep existing meta if already detailed
    if meta.get("calculation") and meta.get("calculation") != "mocked-planner-pandas":
        result["meta"] = meta
        result.setdefault("explanation", meta)
        return result
    cols_used = meta.get("columns_used") or []
    if not cols_used:
        # infer mentioned columns
        mentioned = []
        for c in profile.get("column_names") or []:
            if _mentioned_column([c], question) == c:
                mentioned.append(c)
        cols_used = mentioned
    intent = result.get("intent") or "query"
    calc = meta.get("calculation") or {
        "summary": "dataset profile (pandas describe/count)",
        "missing_values": "isnull().sum() per column",
        "duplicates": "duplicated().sum()",
        "relationships": "numeric correlation (pandas corr)",
        "unusual_patterns": "z-score/outlier scan (pandas)",
        "trend": "groupby period + sum/agg (pandas)",
        "comparison": "group filter + aggregate comparison (pandas)",
        "recommendations": "rule-based findings from pandas metrics",
        "findings": "pandas aggregates/ranking",
        "group_comparison": "groupby + aggregate (pandas)",
        "extremes": "min/max (pandas)",
        "average": "mean (pandas)",
        "total": "sum (pandas)",
        "record_count": "len(df) (pandas)",
    }.get(intent, "deterministic pandas query")
    result["meta"] = _meta(
        columns_used=cols_used,
        filters=meta.get("filters") or [],
        calculation=calc,
        record_count=meta.get("record_count", int(len(df))),
    )
    result.setdefault("explanation", result["meta"])
    return result


_GENERIC_METRIC_TERMS = {
    "sale", "sales", "revenue", "profit", "amount", "cost", "price", "income",
    "value", "quantity", "qty", "unit", "units", "count", "number",
}


def _generic_metric_missing_retry(df, question, history, profile, result):
    """If missing_columns was triggered only by generic metric words, try resolving metric dynamically."""
    if result.get("intent") != "missing_columns":
        return result
    q = _normalize(question)
    # If any clearly missing non-generic dimension term is present, keep the missing_columns response.
    non_generic = []
    for term in ["region", "product", "customer", "employee", "department", "category", "warehouse", "account", "order"]:
        if re.search(r"\b" + re.escape(term) + r"s?\b", q):
            mentioned = _mentioned_column(profile.get("column_names") or [], term)
            if not mentioned:
                non_generic.append(term)
    if non_generic:
        return result

    metric = _infer_metric_from_question(question, profile)
    if not metric:
        numeric = profile.get("numeric_columns") or []
        if len(numeric) == 1:
            metric = numeric[0]
        else:
            if numeric:
                return {
                    "answer": f"Which numeric column should I use? Available numeric columns: {', '.join(numeric[:8])}.",
                    "intent": "clarify",
                    "table": None,
                    "chart": None,
                    "suggestions": [f"What is the total of {numeric[0]}?"] if numeric else [],
                    "meta": _meta(columns_used=[], calculation="none (clarification needed)", record_count=int(len(df))),
                }
            return result

    rewritten = question
    for term in sorted(_GENERIC_METRIC_TERMS, key=len, reverse=True):
        rewritten = re.sub(r"\b" + re.escape(term) + r"\b", metric, rewritten, flags=re.IGNORECASE)
    if rewritten == question:
        rewritten = f"{question} {metric}"
    retry = answer_chatbot_question(df, rewritten, profile=profile, history=history or [])
    retry.setdefault("table", None)
    retry.setdefault("chart", None)
    retry.setdefault("suggestions", suggest_questions(profile))
    retry.setdefault("intent", "unknown")
    if retry.get("intent") != "missing_columns":
        return _enrich_meta(retry, df, rewritten, profile)
    return result


def _extract_simple_filters(question, df, profile):
    q = _normalize(question)
    filters = []
    for col in (profile.get("categorical_columns") or []):
        try:
            values = df[col].dropna().astype(str).unique().tolist()
        except Exception:
            continue
        for val in values[:500]:
            nv = _normalize(val)
            if len(nv) < 2:
                continue
            if re.search(r"\b" + re.escape(nv) + r"\b", q):
                filters.append({"column": col, "op": "eq", "value": str(val)})
    # dedupe
    uniq = []
    seen = set()
    for f in filters:
        k = (f["column"], str(f["value"]).lower())
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    # two values from same column in a comparison question -> not a filter
    if len(uniq) == 2 and uniq[0]["column"] == uniq[1]["column"]:
        if any(w in q for w in ["compare", "versus", "vs", "difference between"]):
            return []
    # If values come from different columns, too ambiguous
    cols = {f["column"] for f in uniq}
    if len(cols) > 1:
        return []
    if len(uniq) == 1:
        return uniq
    return []


def _has_unapplied_filter(question: str, df: pd.DataFrame, profile: dict, result: dict) -> bool:
    """Detect likely filter constraints that deterministic engine didn't apply."""
    meta = result.get("meta") or {}
    if meta.get("filters"):
        return False
    q = _normalize(question)
    cues = [" where ", " filter ", " only ", " for ", " in ", " during ", " after ", " before ", " between ", " since ", " until ", " from "]
    padded = f" {q} "
    if not any(cue in padded for cue in cues):
        return False
    for col in (profile.get("categorical_columns") or []):
        try:
            vals = df[col].dropna().astype(str).unique().tolist()
        except Exception:
            continue
        for v in vals[:200]:
            nv = _normalize(v)
            if len(nv) < 2:
                continue
            if re.search(r"\b" + re.escape(nv) + r"\b", q):
                calc = str(meta.get("calculation") or "").lower()
                ans = str(result.get("answer") or "").lower()
                if nv in ans and ("group" in calc or "by" in calc or "comparison" in calc):
                    continue
                return True
    m = re.search(r"\b(?:in|for|where|only)\s+([a-z0-9][a-z0-9 _-]{1,40})", q)
    if m:
        candidate = _normalize(m.group(1))
        known = set(_normalize(c) for c in (profile.get("column_names") or []))
        for col in (profile.get("categorical_columns") or []):
            try:
                for v in df[col].dropna().astype(str).unique().tolist()[:500]:
                    known.add(_normalize(v))
            except Exception:
                pass
        common = {"total","sum","average","mean","max","min","highest","lowest","top","bottom","all","each","every","the","a","an","dataset","data","rows","records"}
        if candidate and candidate not in known and not any(candidate == c for c in common):
            if not any(tok in known for tok in candidate.split()):
                return True
    if any(cue in padded for cue in [" after ", " before ", " since ", " until ", " between ", " during ", " from "]):
        if profile.get("date_columns"):
            # Date constraints require actual filtering; defer if not applied.
            if any(w in q for w in ["after", "before", "since", "until", "between", "from", "last", "next"]):
                return True
            return False
    return False


def _apply_simple_filters(df, filters):
    out = df
    for f in filters:
        col = f.get("column")
        if col not in out.columns:
            return out.iloc[0:0]
        out = out[out[col].astype(str).str.lower() == str(f.get("value")).lower()]
    return out


def _detect_group_by(question, profile):
    q = _normalize(question)
    if not any(w in q for w in [" by ", " per ", " for each ", " each ", " breakdown ", " grouped by "]):
        return None
    return _mentioned_column(profile.get("categorical_columns") or [], question)


def _grouped_aggregate(df, question, profile, group_col):
    metric = _infer_metric_from_question(question, profile)
    if not metric:
        return None
    q = _normalize(question)
    is_avg = any(w in q for w in ["average", "mean", "avg"])
    op = "mean" if is_avg else "sum"
    temp = pd.DataFrame({
        group_col: df[group_col],
        metric: pd.to_numeric(df[metric], errors="coerce"),
    }).dropna(subset=[group_col])
    grouped = temp.groupby(group_col)[metric].agg(op).dropna().sort_values(ascending=False)
    if grouped.empty:
        return None
    rows = [{"label": str(k), "value": round(float(v), 2)} for k, v in grouped.items()]
    chart_rows = [{group_col: r["label"], metric: r["value"]} for r in rows]
    label = "Average" if is_avg else "Total"
    parts = [
        f"{label} of '{metric}' by '{group_col}' ({len(rows)} groups). "
        f"Top: {rows[0]['label']} with {rows[0]['value']:,.2f}."
    ]
    if len(rows) > 1:
        parts.append(f"Bottom: {rows[-1]['label']} with {rows[-1]['value']:,.2f}.")
    return {
        "answer": " ".join(parts),
        "intent": "group_comparison",
        "table": {"columns": [group_col, metric], "rows": rows},
        "chart": {
            "type": "bar",
            "title": f"{metric} by {group_col}",
            "x_label": group_col,
            "y_label": metric,
            "x_key": group_col,
            "y_key": metric,
            "data": chart_rows[:12],
        },
        "suggestions": suggest_questions(profile),
        "meta": _meta(
            columns_used=[group_col, metric],
            filters=[],
            calculation=f"groupby({group_col}) + {op}({metric}) (pandas)",
            record_count=int(len(df)),
        ),
    }


def _try_filtered_aggregate(df, question, profile, result):
    intent = result.get("intent")
    if intent not in {"total", "average", "extremes", "record_count", "count"}:
        return None
    if not _has_unapplied_filter(question, df, profile, result):
        return None
    filters = _extract_simple_filters(question, df, profile)
    q = _normalize(question)
    if not filters:
        # unknown value / no extractable simple filter
        return {
            "answer": "I can answer that, but I need to apply a specific filter safely. Please rephrase with the exact column and value (for example: 'total Revenue where Region = West').",
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[], filters=[], calculation="none (clarification needed - filter)", record_count=int(len(df))),
        }
    filtered = _apply_simple_filters(df, filters)
    if filtered.empty:
        return {
            "answer": "No matching records were found for the requested filters.",
            "intent": "no_match",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[f["column"] for f in filters], filters=filters, calculation="no matching records after filters", record_count=0),
        }

    metric = _infer_metric_from_question(question, profile)
    if intent == "record_count" or ("how many" in q or "count" in q):
        return {
            "answer": f"Count is {len(filtered):,} for the requested filter.",
            "intent": "count",
            "table": {"columns": ["metric", "value"], "rows": [{"metric": "count(records)", "value": int(len(filtered))}]},
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[f["column"] for f in filters], filters=filters, calculation="count(records) with filters", record_count=int(len(filtered))),
        }
    if not metric:
        return None
    series = pd.to_numeric(filtered[metric], errors="coerce").dropna()
    if series.empty:
        return {
            "answer": f"No matching numeric values were found for '{metric}' with the requested filters.",
            "intent": intent,
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[metric] + [f["column"] for f in filters], filters=filters, calculation=f"{intent}({metric}) on filtered data", record_count=0),
        }
    if intent == "average" or "average" in q or "mean" in q:
        value = float(series.mean())
        label = "Average"
        calc = f"mean({metric})"
    elif intent == "extremes" and any(w in q for w in ["lowest", "minimum", "min"]):
        value = float(series.min())
        label = "Minimum"
        calc = f"min({metric})"
    elif intent == "extremes" and any(w in q for w in ["highest", "maximum", "max"]):
        value = float(series.max())
        label = "Maximum"
        calc = f"max({metric})"
    else:
        value = float(series.sum())
        label = "Total"
        calc = f"sum({metric})"
    return {
        "answer": f"{label} of '{metric}' for the requested filter is {value:,.2f} (records: {len(filtered):,}).",
        "intent": intent,
        "table": {"columns": ["metric", "value", "records"], "rows": [{"metric": calc, "value": round(value, 2), "records": int(len(filtered))}]},
        "chart": None,
        "suggestions": suggest_questions(profile),
        "meta": _meta(columns_used=[metric] + [f["column"] for f in filters], filters=filters, calculation=calc, record_count=int(len(filtered))),
    }


def answer_question_deterministic(df, question, history=None):
    """Return a deterministic, pandas-backed answer for supported questions."""
    if df is None or df.empty:
        return {
            "answer": "Please upload a non-empty dataset first.",
            "intent": "no_dataset",
            "table": None,
            "chart": None,
            "suggestions": [],
            "meta": _meta(calculation="none (no dataset)", record_count=0),
        }
    question = (question or "").strip()
    profile = profile_dataset(df)
    if not question:
        return {
            "answer": "Please enter a question about the dataset.",
            "intent": "empty",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(calculation="none (empty question)", record_count=int(len(df))),
        }

    if _is_greeting(question):
        return {
            "answer": "I can help with questions about the selected dataset. Ask for summaries, totals, averages, min/max, group comparisons, trends, missing values, duplicates, or top/bottom records.",
            "intent": "chat",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(calculation="none (chat response)", record_count=int(len(df))),
        }

    clar = _clarification(question, profile)
    if clar:
        return clar

    result = answer_chatbot_question(df, question, profile=profile, history=history or [])
    result.setdefault("table", None)
    result.setdefault("chart", None)
    result.setdefault("suggestions", suggest_questions(profile))
    result.setdefault("intent", "unknown")
    # Normalize unsupported/help into meaningful message but keep schema
    if result.get("intent") == "missing_columns":
        result = _generic_metric_missing_retry(df, question, history, profile, result)
        if result.get("intent") == "missing_columns":
            result["meta"] = _meta(columns_used=[], calculation="unsupported (missing requested columns)", record_count=int(len(df)))
    elif result.get("intent") == "help":
        result["answer"] = (
            "I couldn't confidently map that question to a supported dataset calculation. "
            "Try asking for a summary, total/average/min/max of a numeric column, top/bottom values, "
            "group-by comparison, monthly trend, missing values, or duplicates. "
            f"Available columns: {', '.join(profile.get('column_names') or [])}."
        )
        result["intent"] = "clarify"
        result["meta"] = _meta(columns_used=[], calculation="none (clarification needed)", record_count=int(len(df)))
    else:
        result = _enrich_meta(result, df, question, profile)

    if result.get("intent") in {"group_comparison", "comparison", "extremes", "total", "average", "trend"} and not _question_has_grounding(question, df, profile):
        result = {
            "answer": "Which metric or column should I use? Please specify a column from this dataset (for example, 'total Sales' or 'which Region has the highest Sales?'). Available columns: " + ", ".join(profile.get("column_names") or []) + ".",
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[], calculation="none (clarification needed)", record_count=int(len(df))),
        }

    if result.get("intent") in {"total", "average"}:
        group_col = _detect_group_by(question, profile)
        if group_col:
            grouped = _grouped_aggregate(df, question, profile, group_col)
            if grouped is not None:
                result = grouped

    filtered_result = _try_filtered_aggregate(df, question, profile, result)
    if filtered_result is not None:
        result = filtered_result
    elif _has_unapplied_filter(question, df, profile, result):
        result = {
            "answer": "I can answer that, but I need to apply a specific filter safely. Please rephrase with the exact column and value (for example: 'total Revenue where Region = West').",
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile),
            "meta": _meta(columns_used=[], filters=[], calculation="none (clarification needed - filter)", record_count=int(len(df))),
        }

    result.setdefault("explanation", result.get("meta"))
    return result


def try_answer_deterministically(df, question, history=None):
    """Return deterministic result when it is a confident/supported answer, else None."""
    result = answer_question_deterministic(df, question, history=history)
    intent = result.get("intent")
    if intent in {"chat", "empty", "no_dataset"}:
        return result
    # supported grounded answers
    if intent in SUPPORTED_INTENTS or (result.get("table") is not None) or (result.get("chart") is not None):
        return result
    # clarify/missing_columns/unsupported are useful responses (not generic error)
    if intent in {"clarify", "missing_columns", "unsupported", "unknown"}:
        return result
    return result
