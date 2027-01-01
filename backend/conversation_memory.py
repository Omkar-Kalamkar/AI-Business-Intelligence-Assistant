"""Conversation memory and context resolution for chatbot follow-ups.

Stores conversation metadata/messages in the existing SQLite DB and resolves
simple referential follow-up questions deterministically before query execution.
"""
from __future__ import annotations

import json
import re
from contextlib import closing
from typing import Any

import insight_history
from chatbot_engine import _mentioned_column, _normalize, profile_dataset


MAX_MESSAGES = 200
MAX_CONTEXT_MESSAGES = 12
MAX_STORED_CONTENT = 4000

REFERENCE_MARKERS = {
    "it", "its", "that", "those", "them", "their", "same",
    "previous", "above", "earlier", "before", "last", "former", "latter",
}

METRIC_TERMS = {
    "revenue", "sales", "sale", "profit", "margin", "cost", "price",
    "income", "amount", "quantity", "qty", "units", "unit", "stock",
    "count", "total", "average", "mean", "max", "min",
}

PERIOD_TERMS = {
    "month", "monthly", "year", "yearly", "quarter", "quarterly",
    "week", "weekly", "day", "daily", "date", "period",
}


def _now():
    return insight_history._now()


def _connect():
    return insight_history._connect()


def ensure_tables():
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id INTEGER NOT NULL,
                    workspace_id INTEGER,
                    dataset_id INTEGER,
                    dataset_name TEXT,
                    title TEXT,
                    context_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_message_at TEXT,
                    FOREIGN KEY(owner_id) REFERENCES users(id),
                    FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
                    FOREIGN KEY(dataset_id) REFERENCES insight_history(id)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_conversations_owner_updated ON conversations (owner_id, updated_at DESC)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_conversations_owner_dataset ON conversations (owner_id, dataset_id, updated_at DESC)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_conversation_messages_conv ON conversation_messages (conversation_id, id ASC)"
            )


def _json_dump(value):
    return json.dumps(value, default=str, ensure_ascii=False)


def _json_load(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def _conversation_row(row, message_count=None):
    if row is None:
        return None
    data = dict(row)
    data["context"] = _json_load(data.pop("context_json", None), {})
    if message_count is not None:
        data["message_count"] = message_count
    return data


def _message_row(row):
    data = dict(row)
    data["meta"] = _json_load(data.pop("meta_json", None), {})
    return data


def _title_from_question(question: str) -> str:
    cleaned = re.sub(r"\s+", " ", (question or "").strip())
    if not cleaned:
        return "New conversation"
    return cleaned[:60] + ("..." if len(cleaned) > 60 else "")


def create_conversation(owner_id: int, workspace_id=None, dataset_id=None, dataset_name=None, title=None):
    ensure_tables()
    now = _now()
    with closing(_connect()) as connection:
        with connection:
            cur = connection.execute(
                """
                INSERT INTO conversations
                    (owner_id, workspace_id, dataset_id, dataset_name, title, context_json, created_at, updated_at, last_message_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    owner_id,
                    workspace_id,
                    dataset_id,
                    dataset_name,
                    (title or "New conversation").strip()[:120],
                    _json_dump({}),
                    now,
                    now,
                    None,
                ),
            )
            conv_id = cur.lastrowid
            row = connection.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
    return _conversation_row(row, message_count=0)


def get_conversation(conversation_id: int, owner_id: int):
    ensure_tables()
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT * FROM conversations WHERE id = ? AND owner_id = ?",
            (conversation_id, owner_id),
        ).fetchone()
        if row is None:
            return None
        count = connection.execute(
            "SELECT COUNT(*) AS c FROM conversation_messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()["c"]
    return _conversation_row(row, message_count=count)


def list_conversations(owner_id: int, workspace_id=None, dataset_id=None, limit=30, offset=0):
    ensure_tables()
    conditions = ["c.owner_id = ?"]
    params: list[Any] = [owner_id]
    if workspace_id is not None:
        conditions.append("c.workspace_id = ?")
        params.append(workspace_id)
    if dataset_id is not None:
        conditions.append("c.dataset_id = ?")
        params.append(dataset_id)
    where = " AND ".join(conditions)
    with closing(_connect()) as connection:
        rows = connection.execute(
            f"""
            SELECT c.*, (
                SELECT COUNT(*) FROM conversation_messages m WHERE m.conversation_id = c.id
            ) AS message_count
            FROM conversations c
            WHERE {where}
            ORDER BY COALESCE(c.last_message_at, c.updated_at) DESC, c.id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
        total = connection.execute(
            f"SELECT COUNT(*) AS total FROM conversations c WHERE {where}",
            params,
        ).fetchone()["total"]
    items = []
    for row in rows:
        d = dict(row)
        msg_count = d.pop("message_count", 0)
        items.append(_conversation_row(d, message_count=msg_count))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def list_messages(conversation_id: int, owner_id: int, limit=MAX_MESSAGES):
    conv = get_conversation(conversation_id, owner_id)
    if conv is None:
        return None
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT * FROM conversation_messages
            WHERE conversation_id = ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()
    return [_message_row(r) for r in rows]


def append_message(conversation_id: int, owner_id: int, role: str, content: str, meta=None):
    ensure_tables()
    conv = get_conversation(conversation_id, owner_id)
    if conv is None:
        return None
    now = _now()
    safe_role = "assistant" if str(role).lower() == "assistant" else "user"
    safe_content = str(content or "")[:MAX_STORED_CONTENT]
    with closing(_connect()) as connection:
        with connection:
            cur = connection.execute(
                """
                INSERT INTO conversation_messages (conversation_id, role, content, meta_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (conversation_id, safe_role, safe_content, _json_dump(meta or {}), now),
            )
            connection.execute(
                """
                UPDATE conversations
                SET updated_at = ?, last_message_at = ?
                WHERE id = ? AND owner_id = ?
                """,
                (now, now, conversation_id, owner_id),
            )
            row = connection.execute(
                "SELECT * FROM conversation_messages WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
    return _message_row(row)


def touch_conversation_dataset(conversation_id: int, owner_id: int, dataset_id=None, dataset_name=None):
    ensure_tables()
    now = _now()
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                """
                UPDATE conversations
                SET dataset_id = ?, dataset_name = ?, updated_at = ?
                WHERE id = ? AND owner_id = ?
                """,
                (dataset_id, dataset_name, now, conversation_id, owner_id),
            )
    return get_conversation(conversation_id, owner_id)


def update_conversation_context(conversation_id: int, owner_id: int, context: dict):
    ensure_tables()
    now = _now()
    safe = dict(context or {})
    # keep context compact
    for key in ("recent_messages",):
        if key in safe and isinstance(safe[key], list):
            safe[key] = safe[key][-6:]
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                """
                UPDATE conversations
                SET context_json = ?, updated_at = ?
                WHERE id = ? AND owner_id = ?
                """,
                (_json_dump(safe), now, conversation_id, owner_id),
            )
    return get_conversation(conversation_id, owner_id)


def _extract_metric_from_question(question: str, df, profile: dict):
    q = _normalize(question)
    numeric = profile.get("numeric_columns") or []
    mentioned = _mentioned_column(numeric, question)
    if mentioned:
        return mentioned
    # common generic names
    for term in ["revenue", "sales", "profit", "quantity", "cost", "price", "amount", "income", "margin", "units", "stock"]:
        if re.search(r"\b" + re.escape(term) + r"s?\b", q):
            # try to map to actual column
            col = _mentioned_column(numeric, term)
            if col:
                return col
    # "total revenue" style when column is named Sales
    if "revenue" in q or "sales" in q:
        for name in numeric:
            nl = str(name).lower()
            if "sale" in nl or "revenue" in nl or "amount" in nl:
                return name
    if "profit" in q:
        for name in numeric:
            if "profit" in str(name).lower() or "margin" in str(name).lower():
                return name
    return None


def _extract_group_from_question(question: str, df, profile: dict):
    q = _normalize(question)
    categorical = profile.get("categorical_columns") or []
    mentioned = _mentioned_column(categorical, question)
    if mentioned:
        return mentioned
    # by <column>
    m = re.search(r"\b(?:by|per|for each)\s+([a-z0-9_ ]{2,40})\b", q)
    if m:
        candidate = m.group(1).strip()
        col = _mentioned_column(categorical, candidate)
        if col:
            return col
    return None


def _extract_filters_from_question(question: str, df, profile: dict):
    q = _normalize(question)
    filters = []
    for col in (profile.get("categorical_columns") or []):
        try:
            values = df[col].dropna().astype(str).unique().tolist()
        except Exception:
            continue
        for value in values[:500]:
            nv = _normalize(value)
            if len(nv) < 2:
                continue
            if re.search(r"\b" + re.escape(nv) + r"\b", q):
                filters.append({"column": col, "op": "eq", "value": str(value)})
    # dedupe; if conflicting values for same column in compare query, skip
    dedup = []
    seen = set()
    for f in filters:
        k = (f["column"], str(f["value"]).lower())
        if k not in seen:
            seen.add(k)
            dedup.append(f)
    by_col: dict[str, list] = {}
    for f in dedup:
        by_col.setdefault(f["column"], []).append(f)
    out = []
    for col, items in by_col.items():
        if len(items) == 1:
            out.append(items[0])
        else:
            # comparison question may mention two values; don't treat as filter
            if not any(w in q for w in ["compare", "vs", "versus", "difference between"]):
                # ambiguous
                return {"ambiguous": True, "filters": []}
    return {"ambiguous": False, "filters": out}


def _extract_time_period(question: str):
    q = _normalize(question)
    # explicit month name/year simple capture
    m = re.search(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])\b", q)
    if m:
        return {"type": "month", "value": f"{m.group(1)}-{int(m.group(2)):02d}"}
    m = re.search(r"\b(20\d{2})\b", q)
    if m and any(w in q for w in ["year", "yearly", "in", "for", "during"]):
        return {"type": "year", "value": m.group(1)}
    if "last month" in q:
        return {"type": "relative_month", "value": "last_month"}
    if "this month" in q:
        return {"type": "relative_month", "value": "this_month"}
    if "previous month" in q or "prior month" in q:
        return {"type": "relative_month", "value": "previous_month"}
    return None





def context_from_history(history: list[dict] | None, df=None, profile: dict | None = None) -> dict:
    """Best-effort context extraction from recent chat messages (fallback only)."""
    history = history or []
    if not history:
        return {}
    profile = profile or (profile_dataset(df) if df is not None else {})
    ctx = {}
    # Walk from latest to oldest to capture most recent useful info.
    last_user = None
    last_assistant = None
    for msg in reversed(history):
        role = str((msg or {}).get("role", "")).lower()
        content = (msg or {}).get("content")
        if role == "user" and last_user is None and content:
            last_user = str(content)
        if role == "assistant" and last_assistant is None and content:
            last_assistant = str(content)
        if last_user and last_assistant:
            break

    # Use the latest user question as seed
    if last_user:
        ctx["last_question"] = last_user
        q = _normalize(last_user)
        # metric
        metric = _mentioned_column((profile.get("numeric_columns") or []), last_user)
        if not metric:
            for word, candidates in [("sales", ["sales","revenue","amount"]),("profit",["profit","margin"]),("quantity",["quantity","qty","units"])]:
                if re.search(r"\b"+re.escape(word)+r"s?\b", q):
                    metric = _mentioned_column((profile.get("numeric_columns") or []), word) or word
                    break
        if metric:
            ctx["last_metric"] = metric
        # group
        for col in (profile.get("categorical_columns") or []):
            col_norm = _normalize(col)
            if col_norm and (col_norm in q or col_norm.rstrip("s") in q.split()):
                ctx["last_group_by"] = col
                break
        if not ctx.get("last_group_by"):
            for alias, names in {"region":["region","area","location"],"product":["product","item","category"],"customer":["customer","client"]}.items():
                if any(re.search(r"\b"+re.escape(n)+r"s?\b", q) for n in names):
                    m = _mentioned_column((profile.get("categorical_columns") or []), alias)
                    if m:
                        ctx["last_group_by"] = m
                        break
        # filters/entities from question text
        if df is not None:
            try:
                filt = _extract_filters_from_question(last_user, df, profile)
                if not filt.get("ambiguous") and filt.get("filters"):
                    ctx["last_filters"] = filt["filters"][:2]
                    f0 = ctx["last_filters"][0]
                    ctx["last_top_entity"] = {"column": f0.get("column"), "value": f0.get("value")}
                    ctx["last_top_dimension"] = f0.get("column")
            except Exception:
                pass
        # intent hint
        if any(k in q for k in ["highest", "lowest", "top", "bottom", "most", "least"]):
            ctx["last_intent"] = "metric_extreme"
        elif "compare" in q or " vs " in q:
            ctx["last_intent"] = "group_comparison"

    # Try extract top entity from assistant answer like "West region..." when question asked highest by region
    if last_assistant and ctx.get("last_group_by") and not ctx.get("last_top_entity"):
        ans = str(last_assistant)
        # look for a known categorical value in answer
        try:
            if df is not None and ctx.get("last_group_by") in df.columns:
                col = ctx["last_group_by"]
                vals = df[col].dropna().astype(str).unique().tolist()
                # prefer longer matches
                vals = sorted(vals, key=lambda x: len(str(x)), reverse=True)[:200]
                ans_low = ans.lower()
                for v in vals:
                    sv = str(v).strip()
                    if sv and sv.lower() in ans_low:
                        ctx["last_top_entity"] = {"column": col, "value": sv}
                        ctx["last_top_dimension"] = col
                        break
        except Exception:
            pass

    # last answer summary
    if last_assistant:
        ctx["last_answer_summary"] = " ".join(str(last_assistant).split())[:220]
    return ctx
def extract_top_entity(result: dict, profile: dict):
    table = result.get("table") or {}
    rows = table.get("rows") or []
    if not rows:
        return None
    first = rows[0] if isinstance(rows[0], dict) else None
    if not isinstance(first, dict):
        return None
    cat_cols = set((profile or {}).get("categorical_columns") or [])
    # prefer known category columns
    for k, v in first.items():
        if k in cat_cols and str(v).strip() and str(k).lower() not in {"month", "year", "date"}:
            return {"column": k, "value": str(v)}
    # fallback: first non-numeric-looking string field that is not a metric
    numeric = set((profile or {}).get("numeric_columns") or [])
    for k, v in first.items():
        if k in numeric:
            continue
        if isinstance(v, (int, float)):
            continue
        sv = str(v).strip()
        if sv:
            return {"column": k, "value": sv}
    return None
def derive_context_from_turn(question: str, result: dict, df, profile: dict, previous: dict | None = None):
    previous = previous or {}
    meta = result.get("meta") or {}
    intent = result.get("intent")
    metric = _extract_metric_from_question(question, df, profile)
    if not metric:
        cols = meta.get("columns_used") or []
        numeric = set(profile.get("numeric_columns") or [])
        for c in cols:
            if c in numeric:
                metric = c
                break
    group_by = _extract_group_from_question(question, df, profile)
    filt = _extract_filters_from_question(question, df, profile)
    filters = filt["filters"] if not filt.get("ambiguous") else (previous.get("filters") or [])
    period = _extract_time_period(question)

    # if answer was grouped result, capture group column
    if not group_by and isinstance(result.get("table"), dict):
        tcols = result["table"].get("columns") or []
        cats = set(profile.get("categorical_columns") or [])
        for c in tcols:
            if c in cats:
                group_by = c
                break

    context = {
        "dataset_id": previous.get("dataset_id"),
        "last_question": (question or "")[:500],
        "last_intent": intent,
        "last_metric": metric or previous.get("last_metric"),
        "last_group_by": group_by or previous.get("last_group_by"),
        "last_filters": filters if filters else (previous.get("last_filters") or []),
        "last_time_period": period or previous.get("last_time_period"),
        "last_columns_used": meta.get("columns_used") or previous.get("last_columns_used") or [],
        "last_record_count": meta.get("record_count", previous.get("last_record_count")),
        "last_answer_summary": (result.get("answer") or "")[:300],
    }
    # keep only safe compact context
    return context


def _has_reference(question: str) -> bool:
    q = _normalize(question)
    tokens = set(q.split())
    # common non-follow-up phrases
    if re.search(r"\bthis\s+(dataset|data|file|report|table|upload)\b", q):
        # allow only when also has explicit pronoun reference like "same as this..." etc.
        if not (tokens & (REFERENCE_MARKERS - {"same"})):
            pass
    if tokens & REFERENCE_MARKERS:
        # avoid false positive on "last month" as follow-up when it's a concrete period in a standalone query? keep it simple
        return True
    # short follow-up like "and profit" / "what about profit"
    if re.match(r"^(and|also|what about|how about)\b", q):
        return True
    return False


def _question_mentions_new_metric(question: str, profile: dict) -> str | None:
    q = _normalize(question)
    numeric = profile.get("numeric_columns") or []
    # direct column mention
    mentioned = _mentioned_column(numeric, question)
    if mentioned:
        return mentioned
    # common metric words
    for word in ["profit", "revenue", "sales", "quantity", "cost", "price", "margin", "income", "amount", "units", "stock"]:
        if re.search(r"\b" + re.escape(word) + r"s?\b", q):
            col = _mentioned_column(numeric, word) or word
            return col
    return None


def _mentions_different_group_value(question: str, df, profile: dict, context: dict):
    filters = _extract_filters_from_question(question, df, profile)
    if filters.get("ambiguous"):
        return None
    vals = filters.get("filters") or []
    if not vals:
        return None
    return vals


def resolve_followup_question(question: str, df, context: dict | None):
    """Return (resolved_question, clarification_message_or_None, used_context_bool)."""
    context = context or {}
    raw = (question or "").strip()
    if not raw:
        return raw, None, False
    profile = profile_dataset(df)
    q = _normalize(raw)

    if not _has_reference(raw):
        # Still may be short follow-up like "show profit" / "and profit"
        if not (re.match(r"^(and|also|what about|how about)\b", q) or (len(q.split()) <= 4 and _question_mentions_new_metric(raw, profile))):
            return raw, None, False

    last_metric = context.get("last_metric")
    last_group = context.get("last_group_by")
    last_filters = context.get("last_filters") or []
    last_period = context.get("last_time_period")

    mentioned_metric = _question_mentions_new_metric(raw, profile)
    mentioned_group = _extract_group_from_question(raw, df, profile)
    new_filters = _mentions_different_group_value(raw, df, profile, context)

    # Pattern: "show its profit" / "what about profit" (same scope, different metric)
    if mentioned_metric and (("its" in q.split()) or ("their" in q.split()) or q.startswith("show ") or q.startswith("what about") or q.startswith("how about") or q.startswith("and ")):
        top_entity = context.get("last_top_entity") or {}
        scope_value = None
        if last_filters:
            scope_value = str(last_filters[0].get("value"))
        elif isinstance(top_entity, dict) and top_entity.get("value") and any(tok in q.split() for tok in ["it", "its", "that", "this", "their", "them"]):
            scope_value = str(top_entity.get("value"))
        elif last_group and context.get("last_intent") == "group_comparison":
            if not new_filters and any(tok in q.split() for tok in ["it", "its", "that", "this", "their", "them"]):
                return raw, "Which specific item should I use from the previous result? Please name it (for example, 'show profit for North region').", True

        metric_word = mentioned_metric
        agg = "total"
        if re.search(r"\b(average|avg|mean)\b", q):
            agg = "average"
        elif re.search(r"\b(max|maximum|highest|top)\b", q):
            agg = "maximum"
        elif re.search(r"\b(min|minimum|lowest|bottom)\b", q):
            agg = "minimum"
        elif re.search(r"\b(count|how many|number of)\b", q):
            agg = "count"

        if scope_value and not new_filters:
            return f"What is the {agg} {metric_word} for {scope_value}?", None, True

        resolved = re.sub(r"^(show\s+)?(its|their|the)\s+", "show ", raw, flags=re.IGNORECASE).strip()
        if resolved.lower() != q:
            return resolved, None, True

    # Pattern: "now for East region" / "what about South?" (same metric/intent, different entity)
    if new_filters and last_metric:
        # replace/append filter in a simple form
        f = new_filters[0]
        if last_intent == "group_comparison" and last_group:
            resolved = f"Compare {last_metric} by {last_group} for {f['value']}" if "compare" in q else f"Which {last_group} has highest {last_metric} for {f['value']}?"
            # Better: keep it natural but explicit
            resolved = f"Show total {last_metric} for {f['value']}" if "total" in q or "sum" in q else f"Show {last_metric} for {f['value']}"
            return resolved, None, True
        return f"What is the {last_metric} for {f['value']}?", None, True

    # Metric pronoun reference like "total of that" / "average of it" (same metric, maybe different aggregation)
    q_tokens = set(re.findall(r"[a-z']+", q))
    if (not mentioned_metric) and last_metric and (q_tokens & {"it", "its", "that", "this"}):
        if re.search(r"\b(total|sum|average|avg|mean|count|minimum|maximum|min|max|value)\b", q):
            resolved = re.sub(r"\b(of\s+)?(it|its|that|this)\b", f"of {last_metric}", raw, flags=re.IGNORECASE).strip()
            if last_filters and not new_filters:
                scope = " ".join([f"for {f['value']}" for f in last_filters])
                if scope.lower() not in resolved.lower():
                    resolved = f"{resolved} {scope}".strip()
            if resolved.lower() != q:
                return resolved, None, True

    # If question is just a new group request after metric question: "which region..." handled by deterministic engine directly.
    # If unresolved pronoun remains
    if any(tok in q.split() for tok in ["it", "its", "that", "this", "their", "them"]):
        return raw, "I’m not sure what that refers to. Please specify the metric or item name (for example, 'profit for West region').", True

    return raw, None, False