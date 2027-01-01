import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd
from fastapi import Depends, FastAPI, UploadFile, File, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from auth import current_admin, current_writer, get_current_user, router as auth_router
import auth_db
from chatbot_engine import (
    profile_dataset,
    suggest_questions,
)
import conversation_memory
from llm_chat import LLMChatError, ask_with_llm_plan
from query_processor import try_answer_deterministically
from analytics import generate_analysis, compare_sales
from anomaly_detection import detect_anomalies, detect_trend_anomalies
from data_processing import (
    MAX_UPLOAD_BYTES,
    UploadTooLarge,
    clean_dataset,
    load_dataset,
    load_persisted_dataset,
    persist_dataset_dataframe,
    sanitize_filename,
)
from excel_report import build_excel_report
from kpi_alerts import generate_kpi_alerts
from recommendations import generate_recommendations
from forecasting import generate_forecast
from insights_engine import build_executive_summary, compute_correlations, compute_key_findings
from report import build_pdf_report
from reporting import (
    ReportValidationError,
    build_report_payload,
    validate_report_payload,
)
from root_cause import analyze_root_cause
import insight_history
import dashboard_store
from dashboard_builder import CHART_TYPES, AGGREGATIONS, compute_chart_data, infer_columns, suggest_kpis
from dashboard_filters import apply_dashboard_filters, collect_filter_options
from table_analytics import build_table_view


logger = logging.getLogger("bi_assistant")


def _cors_origins():
    configured = os.environ.get("CORS_ALLOW_ORIGINS")
    if configured:
        return [
            origin.strip()
            for origin in configured.split(",")
            if origin.strip() and origin.strip() != "*"
        ]
    return [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

app = FastAPI(
    title="AI Business Intelligence Assistant",
    description="Analyze business datasets using Python and AI",
    version="1.1.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

app.include_router(auth_router)


@dataclass
class DatasetState:
    df: object = None
    meta: dict | None = None
    analysis: dict | None = None
    insights: dict | None = None


_dataset_states: dict[int, DatasetState] = {}


def _workspace_id_for(user):
    ws = insight_history.get_personal_workspace_id(user["id"])
    if ws is None:
        ws = insight_history.ensure_personal_workspace(
            user["id"], full_name=user.get("full_name"), email=user.get("email")
        )
    return ws


def _state_key(user_id, workspace_id):
    return f"{int(user_id)}:{int(workspace_id)}"


def _state_for(user):
    workspace_id = _workspace_id_for(user)
    key = _state_key(user["id"], workspace_id)
    return _dataset_states.setdefault(key, DatasetState()), workspace_id


def reset_dataset_states():
    _dataset_states.clear()


def _dataset_hash(df):
    try:
        hashed = pd.util.hash_pandas_object(df, index=True).values
        digest = hashlib.sha256(hashed.tobytes()).hexdigest()
    except (TypeError, ValueError):
        payload = df.to_json(orient="records", date_format="iso")
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return digest


def _pdf_filename(filename, insight_id=None):
    base = os.path.splitext(sanitize_filename(filename))[0]
    safe = "".join(
        character
        if character.isascii() and (character.isalnum() or character in "._-")
        else "_"
        for character in base
    )
    safe = safe.strip("._") or "insight"
    suffix = f"_{insight_id}" if insight_id else ""
    return f"{safe[:70]}{suffix}.pdf"


def _report_filename(filename, extension, report_id=None):
    base = os.path.splitext(sanitize_filename(filename))[0]
    safe = "".join(
        character
        if character.isascii() and (character.isalnum() or character in "._-")
        else "_"
        for character in base
    )
    safe = safe.strip("._") or "report"
    suffix = f"_{report_id}" if report_id else ""
    return f"{safe[:60]}{suffix}.{extension}"


class ChatMessage(BaseModel):
    role: str = Field(min_length=1, max_length=20)
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    dataset_id: int | None = Field(default=None, ge=1)
    conversation_id: int | None = Field(default=None, ge=1)
    history: list[ChatMessage] = Field(default_factory=list, max_length=12)


class MiniChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    dataset_id: int | None = Field(default=None, ge=1)
    conversation_id: int | None = Field(default=None, ge=1)
    history: list[ChatMessage] = Field(default_factory=list, max_length=12)


class CompareRequest(BaseModel):
    dimension: str = Field(min_length=1, max_length=50)
    item1: str = Field(min_length=1, max_length=200)
    item2: str = Field(min_length=1, max_length=200)


class ReportRequest(BaseModel):
    title: str = Field(
        default="Business Intelligence Report",
        min_length=1,
        max_length=120,
    )
    notes: str = Field(default="", max_length=1000)


class ShareReportRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    permission: str = Field(default="view", max_length=20)


def _require_workspace_access(workspace_id, current_user, allow_admin=True):
    ws = insight_history.get_workspace(workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if allow_admin and current_user["role"] == "admin":
        return ws
    if not insight_history.is_workspace_member(workspace_id, current_user["id"]):
        raise HTTPException(status_code=403, detail="Workspace access denied.")
    return ws


def _resolve_workspace_id(current_user, workspace_id=None):
    if workspace_id is None:
        return _workspace_id_for(current_user)
    _require_workspace_access(workspace_id, current_user, allow_admin=True)
    return int(workspace_id)


def _can_access_report(record, current_user):
    if record is None or record.get("kind") != "business_report":
        return False
    if current_user["role"] == "admin":
        return True
    if record.get("owner_id") == current_user["id"]:
        return True
    ws_id = record.get("workspace_id")
    if ws_id is not None and insight_history.is_workspace_member(ws_id, current_user["id"]):
        # workspace members can read reports in workspace; writes still owner/writer-checked separately
        return True
    return insight_history.has_report_share(record["id"], current_user["id"])


def _can_access_dataset(record, current_user):
    if record is None or record.get("kind") != "upload_analysis":
        return False
    if current_user["role"] == "admin":
        return True
    if record.get("owner_id") == current_user["id"]:
        return True
    ws_id = record.get("workspace_id")
    if ws_id is not None and insight_history.is_workspace_member(ws_id, current_user["id"]):
        return True
    return insight_history.has_dataset_share(record["id"], current_user["id"])


def _can_edit_dataset(record, current_user):
    if record is None or record.get("kind") != "upload_analysis":
        return False
    if current_user["role"] == "admin":
        return True
    if record.get("owner_id") == current_user["id"]:
        return True
    share = insight_history.get_dataset_share(record["id"], current_user["id"])
    return bool(share and share.get("permission") == "edit")


def _get_stored_dataset(dataset_id, current_user, manage=False):
    record = insight_history.get_insight(dataset_id)

    if record is None or record.get("kind") != "upload_analysis":
        raise HTTPException(status_code=404, detail="Dataset not found.")

    if manage:
        if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
            raise HTTPException(status_code=404, detail="Dataset not found.")
    elif not _can_access_dataset(record, current_user):
        raise HTTPException(status_code=404, detail="Dataset not found.")

    return record


@app.get("/")
def home():

    return {
        "message": "Welcome to AI Business Intelligence Assistant",
        "status": "Running"
    }


@app.post("/upload")
async def upload_dataset(
    file: UploadFile = File(...),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(current_writer),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    key = _state_key(current_user["id"], ws_id)
    state = _dataset_states.setdefault(key, DatasetState())
    filename = sanitize_filename(file.filename)

    try:
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise UploadTooLarge(
                "The uploaded file is too large. The maximum size is "
                f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
            )

        df = load_dataset(file, content=content)

        original_records = len(df)
        df = clean_dataset(df)

        state.df = df.copy()

        analysis = generate_analysis(df)
        state.analysis = analysis
        state.insights = None

        dataset_hash = _dataset_hash(df)
        state.meta = {
            "dataset_id": uuid.uuid4().hex,
            "filename": filename,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "record_count": int(len(df)),
            "dataset_hash": dataset_hash,
            "workspace_id": ws_id,
        }

        saved = insight_history.save_insight(
            filename=filename,
            payload={"analysis": analysis},
            kind="upload_analysis",
            dataset_hash=dataset_hash,
            record_count=int(len(df)),
            owner_id=current_user["id"],
            workspace_id=ws_id,
        )
        try:
            storage_path = persist_dataset_dataframe(saved["id"], df)
            rec = insight_history.get_insight(saved["id"])
            if rec and isinstance(rec.get("payload"), dict):
                payload = rec["payload"]
                payload["storage_path"] = storage_path
                payload["columns"] = [str(c) for c in df.columns]
                insight_history.update_insight_payload(saved["id"], payload)
        except Exception:
            logger.exception("Dataset persistence failed (dashboard charts may require re-upload)")
        insight_history.log_activity(
            ws_id, current_user["id"], "dataset.uploaded", "dataset", saved["id"],
            {"filename": filename, "record_count": int(len(df))},
        )

        preview = json.loads(
            df.head(5).to_json(orient="records", date_format="iso")
        )

        return {
            "message": "Dataset analyzed successfully!",
            "filename": filename,
            "original_records": original_records,
            "cleaned_records": len(df),
            "row_count": int(len(df)),
            "column_count": int(len(df.columns)),
            "columns": infer_columns(df),
            "analysis": analysis,
            "preview": preview,
            "dataset_id": state.meta["dataset_id"],
            "uploaded_at": state.meta["uploaded_at"],
            "workspace_id": ws_id,
        }

    except UploadTooLarge as error:
        raise HTTPException(status_code=413, detail=str(error))

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    except HTTPException:
        raise

    except Exception:
        logger.exception("Dataset upload failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to upload and analyze the dataset."
        )



@app.get("/health")
def health():

    return {
        "status": "healthy"
    }


def _safe_meta(meta):
    if not isinstance(meta, dict):
        return None
    return {
        "columns_used": list(meta.get("columns_used") or []),
        "filters": list(meta.get("filters") or []),
        "calculation": meta.get("calculation"),
        "record_count": meta.get("record_count"),
    }


def _chat_payload(question, result, context_used=False, dataset_id=None, filename=None, conversation_id=None):
    result = result or {}
    error = result.get("error")
    if error is None and str(result.get("intent") or "") == "error":
        error = result.get("answer")
    return {
        "question": question,
        "answer": result.get("answer") or "I could not answer that question from the available data.",
        "context_used": bool(context_used),
        "intent": result.get("intent") or "unknown",
        "meta": _safe_meta(result.get("meta") or result.get("explanation")) or _safe_meta(
            {"columns_used": [], "filters": [], "calculation": "unknown", "record_count": None}
        ),
        "table": result.get("table"),
        "chart": result.get("chart"),
        "suggestions": result.get("suggestions") or [],
        "dataset_id": dataset_id,
        "filename": filename,
        "conversation_id": conversation_id,
        "error": error,
    }


def _chat_response(question, result, context_used=False, dataset_id=None, filename=None, conversation_id=None):
    return _chat_payload(
        question,
        result,
        context_used=context_used,
        dataset_id=dataset_id,
        filename=filename,
        conversation_id=conversation_id,
    )


def _with_safe_chat_error():
    return {
        "answer": "The assistant could not answer that question from the available data.",
        "intent": "error",
        "table": None,
        "chart": None,
        "suggestions": [],
        "meta": {
            "columns_used": [],
            "filters": [],
            "calculation": "unavailable (assistant error)",
            "record_count": None,
        },
    }


def _answer_with_business_ai(df, question, history):
    local = None
    try:
        local = _deterministic_chat_result(df, question, history)
    except Exception:
        logger.exception("Deterministic chat pre-check failed")
        local = None

    if _is_confident_deterministic(local):
        result = local
    else:
        try:
            result = ask_with_llm_plan(df, question, history=history)
        except LLMChatError as error:
            logger.warning("LLM chat unavailable, using deterministic fallback: %s", error)
            result = local
            if result is None:
                try:
                    result = _deterministic_chat_result(df, question, history)
                except Exception:
                    logger.exception("Deterministic chat fallback failed")
                    result = _with_safe_chat_error()
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error))
        except Exception:
            logger.exception("Business AI question answering failed")
            result = local
            if result is None:
                try:
                    result = _deterministic_chat_result(df, question, history)
                except Exception:
                    result = _with_safe_chat_error()

    result = result or _with_safe_chat_error()
    result["meta"] = _safe_meta(result.get("meta") or result.get("explanation")) or _safe_meta(
        {"columns_used": [], "filters": [], "calculation": "unknown", "record_count": None}
    )
    result.setdefault("table", None)
    result.setdefault("chart", None)
    result.setdefault("suggestions", [])
    result.setdefault("intent", "unknown")
    return result


def _deterministic_chat_result(df, question, history):
    result = try_answer_deterministically(df, question, history=history)
    if result is None:
        result = {
            "answer": "I couldn't confidently answer that from the dataset. Please ask a specific question about columns, totals, averages, trends, comparisons, or missing values.",
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": [],
            "meta": {"columns_used": [], "filters": [], "calculation": "none (clarification needed)", "record_count": int(len(df)) if df is not None else None},
        }
    return result


def _is_confident_deterministic(result):
    if not isinstance(result, dict):
        return False
    intent = str(result.get("intent") or "")
    meta = result.get("meta") or {}
    calc = str(meta.get("calculation") or "")
    if intent in {"clarify", "no_match", "missing_columns", "unsupported", "unknown", "chat", "help"}:
        return False
    if intent in {"empty", "no_dataset"}:
        return True
    if intent in {"summary", "missing_values", "duplicates", "relationships", "unusual_patterns", "trend", "comparison", "recommendations", "findings", "group_comparison", "extremes", "average", "total", "record_count", "count", "existing_engine"}:
        return True
    if result.get("table") is not None or result.get("chart") is not None:
        return True
    return False


def _resolve_conversation_for_chat(current_user, workspace_id, dataset_id, conversation_id, question):
    if conversation_id is None:
        conv = conversation_memory.create_conversation(
            owner_id=current_user["id"],
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            dataset_name=None,
            title=conversation_memory._title_from_question(question),
        )
        return conv, True
    conv = conversation_memory.get_conversation(int(conversation_id), current_user["id"])
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    # if conversation is tied to a different dataset, keep it isolated by switching context only when explicit dataset_id provided
    if dataset_id is not None and conv.get("dataset_id") not in (None, dataset_id):
        # create/require a separate conversation for the new dataset to avoid context mixing
        conv = conversation_memory.create_conversation(
            owner_id=current_user["id"],
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            dataset_name=None,
            title=conversation_memory._title_from_question(question),
        )
        return conv, True
    return conv, False


def _conversation_history(conv_id, owner_id, limit=12):
    msgs = conversation_memory.list_messages(conv_id, owner_id, limit=conversation_memory.MAX_MESSAGES) or []
    # use recent messages as chat history
    tail = msgs[-limit:]
    history = []
    for m in tail:
        role = "assistant" if m.get("role") == "assistant" else "user"
        history.append({"role": role, "content": m.get("content") or ""})
    return history


def _safe_store_result_meta(result):
    meta = result.get("meta") or {}
    return {
        "intent": result.get("intent"),
        "meta": {
            "columns_used": list(meta.get("columns_used") or [])[:10],
            "filters": list(meta.get("filters") or [])[:10],
            "calculation": meta.get("calculation"),
            "record_count": meta.get("record_count"),
        },
        "has_table": bool(result.get("table")),
        "has_chart": bool(result.get("chart")),
    }


def _chat_with_memory(request: ChatRequest, current_user, workspace_id=None):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    requested_dataset_id = request.dataset_id

    # If continuing a conversation without explicit dataset_id, bind to the conversation's dataset.
    existing_conv = None
    if request.conversation_id is not None:
        existing_conv = conversation_memory.get_conversation(int(request.conversation_id), current_user["id"])
        if existing_conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        if requested_dataset_id is None and existing_conv.get("dataset_id") is not None:
            requested_dataset_id = int(existing_conv["dataset_id"])
        # If user explicitly switches dataset, keep context isolated by starting a fresh conversation.
        if requested_dataset_id is not None and existing_conv.get("dataset_id") not in (None, int(requested_dataset_id)):
            existing_conv = None

    df, filename, resolved_id = _resolve_chat_dataset(current_user, requested_dataset_id, workspace_id)

    if existing_conv is None:
        conv, _ = _resolve_conversation_for_chat(
            current_user, ws_id, resolved_id, request.conversation_id, request.question
        )
    else:
        conv = existing_conv

    conv_id = conv["id"]
    # Ensure conversation is attached to dataset
    if conv.get("dataset_id") != resolved_id:
        conv = conversation_memory.touch_conversation_dataset(conv_id, current_user["id"], dataset_id=resolved_id, dataset_name=filename) or conv

    # Build history: prefer stored conversation messages; fallback to request.history for backward compat
    stored_history = _conversation_history(conv_id, current_user["id"], limit=12)
    request_history = [m.model_dump() for m in (request.history or [])][-10:]
    history = stored_history if stored_history else request_history

    context = conv.get("context") or {}
    if resolved_id is not None:
        context["dataset_id"] = resolved_id
    # Backward-compatible fallback: derive lightweight context from request history when stored context is empty.
    if (not context.get("last_metric") and not context.get("last_filters") and not context.get("last_question")) and request_history:
        try:
            profile_for_ctx = profile_dataset(df)
            hist_ctx = conversation_memory.context_from_history(request_history, df, profile_for_ctx)
            if hist_ctx:
                for k, v in hist_ctx.items():
                    if v and not context.get(k):
                        context[k] = v
        except Exception:
            pass
    # Resolve follow-ups deterministically using stored context
    resolved_question, clarification, used_context = conversation_memory.resolve_followup_question(request.question, df, context)

    # If ambiguous, do not guess
    if clarification:
        result = {
            "answer": clarification,
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": suggest_questions(profile_dataset(df)),
            "meta": {"columns_used": [], "filters": [], "calculation": "none (clarification needed - follow-up context)", "record_count": int(len(df))},
            "error": None,
        }
        conversation_memory.append_message(conv_id, current_user["id"], "user", request.question, {"dataset_id": resolved_id})
        conversation_memory.append_message(conv_id, current_user["id"], "assistant", result["answer"], {"intent": result["intent"], "clarification": True})
        conversation_memory.update_conversation_context(conv_id, current_user["id"], context)
        return _chat_payload(request.question, result, context_used=True, dataset_id=resolved_id, filename=filename, conversation_id=conv_id)

    # Enrich Gemini path with only relevant context (no raw dataset, no secrets)
    llm_history = history[-8:]
    context_summary = {
        "last_metric": context.get("last_metric"),
        "last_group_by": context.get("last_group_by"),
        "last_filters": context.get("last_filters") or [],
        "last_time_period": context.get("last_time_period"),
        "last_intent": context.get("last_intent"),
        "last_question": context.get("last_question"),
        "last_columns_used": (context.get("last_columns_used") or [])[:8],
    }
    # Pass context via history as a system-like assistant note only when relevant (kept minimal)
    if used_context and any(v for v in context_summary.values()):
        llm_history = llm_history + [{"role": "assistant", "content": "Context summary: " + json.dumps(context_summary, ensure_ascii=False)[:800]}]

    question_for_model = resolved_question
    result = _answer_with_business_ai(df, question_for_model, llm_history)
    # If deterministic/Gemini couldn't use context and question was a reference, ask clarification
    if used_context and result.get("intent") in {"clarify", "unknown", "missing_columns"} and clarification is None:
        # keep the resolved question result but expose that context was used
        pass

    # Safety net: for pronoun follow-ups with a known top entity, ensure we don't return an unscoped aggregate.
    if used_context and question_for_model != request.question:
        top_entity = (context or {}).get("last_top_entity")
        qraw = (request.question or "").lower()
        if isinstance(top_entity, dict) and top_entity.get("column") and top_entity.get("value") and any(t in qraw.split() for t in ["it","its","that","this","their","them"]):
            meta = result.get("meta") or {}
            filters = meta.get("filters") or []
            if not filters:
                # retry with explicit entity scope
                scoped = f"{request.question} for {top_entity['column']} {top_entity['value']}"
                result2 = _answer_with_business_ai(df, scoped, llm_history)
                if (result2.get("meta") or {}).get("filters") or result2.get("intent") not in {"clarify","unknown","missing_columns"}:
                    question_for_model = scoped
                    result = result2

    # Persist messages/context
    conversation_memory.append_message(conv_id, current_user["id"], "user", request.question, {"dataset_id": resolved_id, "resolved_question": question_for_model if used_context else None})
    conversation_memory.append_message(conv_id, current_user["id"], "assistant", result.get("answer") or "", _safe_store_result_meta(result))

    profile = profile_dataset(df)
    new_context = conversation_memory.derive_context_from_turn(question_for_model, result, df, profile, previous=context)
    new_context["dataset_id"] = resolved_id
    top = conversation_memory.extract_top_entity(result, profile)
    if top:
        new_context["last_top_entity"] = top
    elif context.get("last_top_entity") and used_context and not new_filters_detected(request.question, df, profile):
        # preserve previous entity when follow-up still refers to it
        new_context["last_top_entity"] = context.get("last_top_entity")
    conversation_memory.update_conversation_context(conv_id, current_user["id"], new_context)

    return _chat_payload(request.question, result, context_used=used_context, dataset_id=resolved_id, filename=filename, conversation_id=conv_id)


def new_filters_detected(question, df, profile):
    try:
        filt = conversation_memory._extract_filters_from_question(question, df, profile)
        return bool(filt.get("filters")) and not filt.get("ambiguous")
    except Exception:
        return False


@app.post("/ask")
async def ask_question(
    request: ChatRequest,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    return _chat_with_memory(request, current_user, workspace_id=workspace_id)


def _resolve_chat_dataset(current_user, dataset_id=None, workspace_id=None):
    if dataset_id is not None:
        record, df = _resolve_dataset_df(int(dataset_id), current_user, workspace_id)
        return df, record.get("filename"), int(dataset_id)
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    if state.df is not None:
        return state.df, state.meta.get("filename") if state.meta else None, None
    raise HTTPException(
        status_code=400,
        detail="Please upload or select a dataset first."
    )


def _resolve_chatbot_dataset(current_user, dataset_id=None):
    return _resolve_chat_dataset(current_user, dataset_id)


@app.get("/chatbot/profile")
def chatbot_profile(
    dataset_id: int | None = Query(default=None),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    df, filename, resolved_id = _resolve_chat_dataset(current_user, dataset_id, workspace_id)
    try:
        profile = profile_dataset(df)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {
        "dataset_id": resolved_id,
        "filename": filename,
        "profile": profile,
        "suggestions": suggest_questions(profile),
    }


@app.post("/chatbot/ask")
def chatbot_ask(
    request: ChatRequest,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    return _chat_with_memory(request, current_user, workspace_id=workspace_id)


@app.post("/conversations")
def create_conversation(
    dataset_id: int | None = Query(default=None),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    filename = None
    resolved_dataset_id = None
    if dataset_id is not None:
        # validate dataset access
        _, filename, resolved_dataset_id = _resolve_chat_dataset(current_user, dataset_id, workspace_id)
    conv = conversation_memory.create_conversation(
        owner_id=current_user["id"],
        workspace_id=ws_id,
        dataset_id=resolved_dataset_id,
        dataset_name=filename,
        title="New conversation",
    )
    return conv


@app.get("/conversations")
def list_conversations(
    dataset_id: int | None = Query(default=None),
    workspace_id: int | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    return conversation_memory.list_conversations(
        owner_id=current_user["id"],
        workspace_id=ws_id,
        dataset_id=dataset_id,
        limit=limit,
        offset=offset,
    )


@app.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: int,
    current_user=Depends(get_current_user),
):
    conv = conversation_memory.get_conversation(conversation_id, current_user["id"])
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = conversation_memory.list_messages(conversation_id, current_user["id"]) or []
    conv["messages"] = messages
    return conv


@app.post("/compare")
async def compare_dataset(
    request: CompareRequest,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())

    if state.df is None:
        raise HTTPException(
            status_code=400,
            detail="Please upload a dataset first."
        )

    try:
        if request.dimension.lower() not in ["product", "region"]:
            raise ValueError(
                "Dimension must be either product or region."
            )

        result = compare_sales(
            state.df,
            request.dimension,
            request.item1,
            request.item2
        )

        return result

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    except HTTPException:
        raise

    except Exception:
        logger.exception("Dataset comparison failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to compare the selected items right now."
        )


def _require_dataset(state):
    if state.df is None or state.meta is None:
        raise HTTPException(
            status_code=400,
            detail="Please upload a dataset first."
        )


def _build_insights(state, owner_id, workspace_id, save=True):
    df = state.df
    analysis = state.analysis or generate_analysis(df)

    anomalies = detect_anomalies(df)
    trends = detect_trend_anomalies(df)
    root_cause = analyze_root_cause(df, trends)
    alerts = generate_kpi_alerts(df)
    recommendations = generate_recommendations(
        analysis,
        anomalies=anomalies,
        trends=trends,
        root_cause=root_cause,
        alerts=alerts,
    )

    forecast = generate_forecast(df)
    correlations = compute_correlations(df)
    key_findings = compute_key_findings(
        df,
        analysis,
        anomalies=anomalies,
        trends=trends,
        root_cause=root_cause,
        forecast=forecast,
    )
    if correlations.get("available") and correlations.get("items"):
        top = correlations["items"][0]
        key_findings.setdefault("items", []).insert(0, {
            "title": "Top correlation (not causation)",
            "detail": f"{top['column_a']} vs {top['column_b']} shows {top['strength']} {top['direction']} correlation (r={top['coefficient']}). Correlation does not prove causation."
        })
        key_findings["available"] = True
    executive_summary_text = build_executive_summary(
        state.meta["filename"],
        analysis,
        anomalies=anomalies,
        trends=trends,
        root_cause=root_cause,
        forecast=forecast,
        correlations=correlations,
    )

    payload = {
        "dataset_id": state.meta["dataset_id"],
        "filename": state.meta["filename"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": analysis["summary"],
        "insights": analysis.get("insights", []),
        "anomalies": anomalies,
        "trends": trends,
        "root_cause": root_cause,
        "kpi_alerts": alerts,
        "recommendations": recommendations,
        "forecast": forecast,
        "correlations": correlations,
        "key_findings": key_findings,
        "executive_summary_text": executive_summary_text,
        "analysis": analysis,
    }

    insight_id = None
    if save:
        saved = insight_history.save_insight(
            filename=state.meta["filename"],
            payload=payload,
            kind="business_insights",
            dataset_hash=state.meta["dataset_hash"],
            record_count=state.meta["record_count"],
            owner_id=owner_id,
            workspace_id=workspace_id,
        )
        insight_id = saved["id"]
        insight_history.log_activity(
            workspace_id, owner_id, "insights.generated", "insight", insight_id,
            {"filename": state.meta["filename"]},
        )

    payload["insight_id"] = insight_id
    state.insights = payload
    return payload


def _report_response(payload, filename):
    pdf = build_pdf_report(payload, filename=filename)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )


def _report_payload_from_record(record):
    payload = dict(record.get("payload") or {})
    if "anomalies" in payload:
        return payload

    analysis = payload.get("analysis") or {}
    return {
        "filename": record.get("filename"),
        "generated_at": record.get("created_at"),
        "summary": analysis.get("summary", {}),
        "insights": analysis.get("insights", []),
        "recommendations": analysis.get("recommendations", []),
    }


@app.get("/insights")
def business_insights(
    save: bool = Query(default=True),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    if save and current_user["role"] == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewers cannot save new insights.",
        )

    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    _require_dataset(state)

    try:
        return _build_insights(state, current_user["id"], ws_id, save=save)

    except HTTPException:
        raise

    except Exception:
        logger.exception("Insight generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate business insights right now."
        )



@app.get("/forecast")
def get_forecast(
    horizon: int = Query(default=3, ge=1, le=6),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    _require_dataset(state)
    try:
        if state.insights and state.insights.get("forecast") and int(state.insights.get("forecast", {}).get("horizon", horizon)) == horizon:
            return state.insights["forecast"]
        result = generate_forecast(state.df, horizon=horizon)
        if state.insights is None:
            state.insights = {}
        state.insights["forecast"] = result
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Forecast generation failed")
        raise HTTPException(status_code=500, detail=f"Failed to generate forecast: {str(e)}")

@app.get("/report")
def download_report(
    save: bool = Query(default=False),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    if save and current_user["role"] == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewers cannot save new insights.",
        )

    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    _require_dataset(state)

    try:
        payload = state.insights or _build_insights(
            state, current_user["id"], ws_id, save=save
        )
        filename = _pdf_filename(
            state.meta["filename"], payload.get("insight_id")
        )
        return _report_response(payload, filename)

    except HTTPException:
        raise

    except Exception:
        logger.exception("PDF report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the PDF report right now."
        )


@app.get("/report/{insight_id}")
def download_saved_report(
    insight_id: int,
    current_user=Depends(get_current_user),
):
    try:
        record = insight_history.get_insight(insight_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Insight not found.")
        if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
            ws_id = record.get("workspace_id")
            allowed = ws_id is not None and insight_history.is_workspace_member(ws_id, current_user["id"])
            if not allowed and not (record.get("kind") == "business_report" and insight_history.has_report_share(insight_id, current_user["id"])):
                raise HTTPException(status_code=404, detail="Insight not found.")

        payload = _report_payload_from_record(record)
        filename = _pdf_filename(record["filename"], insight_id)
        return _report_response(payload, filename)

    except HTTPException:
        raise

    except Exception:
        logger.exception("Saved PDF report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the PDF report right now."
        )


@app.get("/history")
def history_list(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    try:
        ws_id = _resolve_workspace_id(current_user, workspace_id)
        return insight_history.list_insights(
            limit=limit, offset=offset, workspace_id=ws_id
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("History listing failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to load insight history right now."
        )


@app.get("/history/{insight_id}")
def history_detail(
    insight_id: int,
    current_user=Depends(get_current_user),
):
    try:
        result = insight_history.get_insight(insight_id)
    except Exception:
        logger.exception("History detail lookup failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to load this insight right now."
        )

    if result is None:
        raise HTTPException(status_code=404, detail="Insight not found.")
    ws_id = result.get("workspace_id")
    if current_user["role"] != "admin":
        if ws_id is not None:
            if not insight_history.is_workspace_member(ws_id, current_user["id"]):
                if not (result.get("kind") == "business_report" and insight_history.has_report_share(insight_id, current_user["id"])):
                    raise HTTPException(status_code=404, detail="Insight not found.")
        elif result.get("owner_id") != current_user["id"]:
            raise HTTPException(status_code=404, detail="Insight not found.")

    return result


@app.delete("/history/{insight_id}")
def history_delete(
    insight_id: int,
    current_user=Depends(current_writer),
):
    try:
        record = insight_history.get_insight(insight_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Insight not found.")
        ws_id = record.get("workspace_id")
        if current_user["role"] != "admin":
            if record.get("owner_id") != current_user["id"]:
                raise HTTPException(status_code=404, detail="Insight not found.")
            if ws_id is not None and not insight_history.is_workspace_member(ws_id, current_user["id"]):
                raise HTTPException(status_code=404, detail="Insight not found.")

        deleted = insight_history.delete_insight(insight_id)
    except HTTPException:
        raise
    except Exception:
        logger.exception("History deletion failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to delete this insight right now."
        )

    if not deleted:
        raise HTTPException(status_code=404, detail="Insight not found.")
    insight_history.log_activity(
        ws_id, current_user["id"], "history.deleted", "insight", insight_id,
        {"kind": record.get("kind"), "filename": record.get("filename")},
    )
    return {"deleted": True, "id": insight_id}


def _build_current_report_payload(state, owner_id, workspace_id, request=None, save=True):
    insights = state.insights or _build_insights(state, owner_id, workspace_id, save=save)
    return build_report_payload(
        state.analysis,
        insights,
        filename=state.meta["filename"],
        dataset_id=state.meta["dataset_id"],
        title=request.title if request else None,
        notes=request.notes if request else None,
    )


def _export_response(payload, filename, extension):
    validate_report_payload(payload)

    if extension == "pdf":
        content = build_pdf_report(payload, filename=filename)
        media_type = "application/pdf"
    else:
        content = build_excel_report(payload, filename=filename)
        media_type = (
            "application/vnd.openxmlformats-officedocument"
            ".spreadsheetml.sheet"
        )

    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )


def _get_stored_report(report_id, current_user, write=False):
    record = insight_history.get_insight(report_id)

    if record is None or record.get("kind") != "business_report":
        raise HTTPException(status_code=404, detail="Report not found.")

    if write:
        if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
            raise HTTPException(status_code=404, detail="Report not found.")
    else:
        if not _can_access_report(record, current_user):
            raise HTTPException(status_code=404, detail="Report not found.")

    validate_report_payload(record["payload"])
    return record


@app.post("/reports", status_code=201)
def create_report(
    request: ReportRequest | None = None,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(current_writer),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    _require_dataset(state)

    try:
        payload = _build_current_report_payload(
            state, current_user["id"], ws_id, request
        )
        saved = insight_history.save_insight(
            filename=state.meta["filename"],
            payload=payload,
            kind="business_report",
            dataset_hash=state.meta["dataset_hash"],
            record_count=state.meta["record_count"],
            owner_id=current_user["id"],
            workspace_id=ws_id,
        )
        insight_history.log_activity(
            ws_id, current_user["id"], "report.generated", "report", saved["id"],
            {"filename": state.meta["filename"]},
        )
        result = dict(saved)
        result["report"] = payload
        return result

    except HTTPException:
        raise

    except (ReportValidationError, ValueError) as error:
        logger.exception("Report validation failed")
        raise HTTPException(
            status_code=400,
            detail="The generated report data could not be validated.",
        ) from error

    except Exception:
        logger.exception("Report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the report right now."
        )


@app.get("/reports")
def list_reports(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    try:
        ws_id = _resolve_workspace_id(current_user, workspace_id)
        result = insight_history.list_insights(
            limit=limit,
            offset=offset,
            kind="business_report",
            workspace_id=ws_id,
        )
        shared = insight_history.list_shared_reports_for_user(current_user["id"], limit=50, offset=0)
        seen = {item["id"] for item in result["items"]}
        for item in shared["items"]:
            if item["id"] not in seen:
                result["items"].append({**item, "shared": True})
        result["items"].sort(key=lambda x: x["id"], reverse=True)
        result["total"] = len(result["items"]) if shared["items"] else result["total"]
        return result
    except HTTPException:
        raise
    except Exception:
        logger.exception("Report history listing failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to load report history right now."
        )


@app.get("/reports/current/pdf")
def download_current_report_pdf(
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    _require_dataset(state)

    try:
        payload = _build_current_report_payload(
            state,
            current_user["id"],
            ws_id,
            save=current_user["role"] != "viewer",
        )
        filename = _report_filename(state.meta["filename"], "pdf")
        return _export_response(payload, filename, "pdf")
    except HTTPException:
        raise
    except Exception:
        logger.exception("Current PDF report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the PDF report right now."
        )


@app.get("/reports/current/excel")
def download_current_report_excel(
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    state = _dataset_states.get(_state_key(current_user["id"], ws_id), DatasetState())
    _require_dataset(state)

    try:
        payload = _build_current_report_payload(
            state,
            current_user["id"],
            ws_id,
            save=current_user["role"] != "viewer",
        )
        filename = _report_filename(state.meta["filename"], "xlsx")
        return _export_response(payload, filename, "excel")
    except HTTPException:
        raise
    except Exception:
        logger.exception("Current Excel report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the Excel report right now."
        )


@app.get("/reports/{report_id}")
def get_report(
    report_id: int,
    current_user=Depends(get_current_user),
):
    try:
        return _get_stored_report(report_id, current_user)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Report lookup failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to load this report right now."
        )


@app.delete("/reports/{report_id}")
def delete_report(
    report_id: int,
    current_user=Depends(current_writer),
):
    try:
        record = _get_stored_report(report_id, current_user, write=True)
        deleted = insight_history.delete_insight(report_id)
        if deleted:
            insight_history.delete_report_shares(report_id)
            insight_history.log_activity(
                record.get("workspace_id"), current_user["id"], "report.deleted", "report", report_id,
                {"filename": record.get("filename")},
            )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Report deletion failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to delete this report right now."
        )

    if not deleted:
        raise HTTPException(status_code=404, detail="Report not found.")

    return {"deleted": True, "id": report_id}


@app.get("/reports/{report_id}/pdf")
def download_report_pdf(
    report_id: int,
    current_user=Depends(get_current_user),
):
    try:
        record = _get_stored_report(report_id, current_user)
        filename = _report_filename(record["filename"], "pdf", report_id)
        return _export_response(record["payload"], filename, "pdf")
    except HTTPException:
        raise
    except Exception:
        logger.exception("Saved PDF report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the PDF report right now."
        )


@app.get("/reports/{report_id}/excel")
def download_report_excel(
    report_id: int,
    current_user=Depends(get_current_user),
):
    try:
        record = _get_stored_report(report_id, current_user)
        filename = _report_filename(record["filename"], "xlsx", report_id)
        return _export_response(record["payload"], filename, "excel")
    except HTTPException:
        raise
    except Exception:
        logger.exception("Saved Excel report generation failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate the Excel report right now."
        )


@app.post("/reports/{report_id}/share")
def share_report(
    report_id: int,
    request: ShareReportRequest,
    current_user=Depends(current_writer),
):
    record = _get_stored_report(report_id, current_user, write=True)
    target = auth_db.get_user_by_email(request.email.strip().lower())
    if target is None:
        raise HTTPException(status_code=404, detail="Target user not found.")
    if target["id"] == record.get("owner_id"):
        raise HTTPException(status_code=400, detail="Cannot share report with owner.")
    if request.permission not in ("view",):
        raise HTTPException(status_code=400, detail="Unsupported permission.")

    share = insight_history.create_report_share(
        report_id=report_id,
        workspace_id=record.get("workspace_id"),
        shared_by=current_user["id"],
        shared_with_user_id=target["id"],
        permission=request.permission,
    )
    insight_history.log_activity(
        record.get("workspace_id"), current_user["id"], "report.shared", "report", report_id,
        {"shared_with_user_id": target["id"], "shared_with_email": target["email"]},
    )
    return {"message": "Report shared.", "share": share}


@app.get("/reports/{report_id}/shares")
def list_report_shares(
    report_id: int,
    current_user=Depends(get_current_user),
):
    record = insight_history.get_insight(report_id)
    if record is None or record.get("kind") != "business_report":
        raise HTTPException(status_code=404, detail="Report not found.")
    if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
        raise HTTPException(status_code=404, detail="Report not found.")
    return {"items": insight_history.list_report_shares(report_id)}


@app.delete("/reports/{report_id}/shares/{user_id}")
def revoke_report_share(
    report_id: int,
    user_id: int,
    current_user=Depends(current_writer),
):
    record = insight_history.get_insight(report_id)
    if record is None or record.get("kind") != "business_report":
        raise HTTPException(status_code=404, detail="Report not found.")
    if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
        raise HTTPException(status_code=404, detail="Report not found.")
    removed = insight_history.delete_report_share(report_id, user_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Share not found.")
    insight_history.log_activity(
        record.get("workspace_id"), current_user["id"], "report.share_revoked", "report", report_id,
        {"shared_with_user_id": user_id},
    )
    return {"deleted": True}


@app.get("/datasets")
def list_datasets(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    try:
        ws_id = _resolve_workspace_id(current_user, workspace_id)
        result = insight_history.list_insights(
            limit=limit,
            offset=offset,
            kind="upload_analysis",
            workspace_id=ws_id,
        )
        shared = insight_history.list_shared_datasets_for_user(
            current_user["id"], limit=50, offset=0
        )
        seen = {item["id"] for item in result["items"]}
        for item in shared["items"]:
            if item["id"] not in seen:
                result["items"].append({**item, "shared": True})
        result["items"].sort(key=lambda x: x["id"], reverse=True)
        result["total"] = len(result["items"]) if shared["items"] else result["total"]
        return result
    except HTTPException:
        raise
    except Exception:
        logger.exception("Dataset listing failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to load datasets right now.",
        )


@app.get("/datasets/{dataset_id}")
def get_dataset(
    dataset_id: int,
    current_user=Depends(get_current_user),
):
    try:
        record = _get_stored_dataset(dataset_id, current_user)
        record["shared"] = (
            current_user["role"] != "admin"
            and record.get("owner_id") != current_user["id"]
        )
        return record
    except HTTPException:
        raise
    except Exception:
        logger.exception("Dataset lookup failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to load this dataset right now.",
        )


@app.delete("/datasets/{dataset_id}")
def delete_dataset(
    dataset_id: int,
    current_user=Depends(current_writer),
):
    try:
        record = _get_stored_dataset(dataset_id, current_user)
        if not _can_edit_dataset(record, current_user):
            raise HTTPException(status_code=404, detail="Dataset not found.")
        deleted = insight_history.delete_insight(dataset_id)
        if deleted:
            insight_history.delete_dataset_shares(dataset_id)
            insight_history.log_activity(
                record.get("workspace_id"),
                current_user["id"],
                "dataset.deleted",
                "dataset",
                dataset_id,
                {"filename": record.get("filename")},
            )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Dataset deletion failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to delete this dataset right now.",
        )

    if not deleted:
        raise HTTPException(status_code=404, detail="Dataset not found.")

    return {"deleted": True, "id": dataset_id}


@app.post("/datasets/{dataset_id}/share")
def share_dataset(
    dataset_id: int,
    request: ShareReportRequest,
    current_user=Depends(current_writer),
):
    record = _get_stored_dataset(dataset_id, current_user, manage=True)
    target = auth_db.get_user_by_email(request.email.strip().lower())
    if target is None:
        raise HTTPException(status_code=404, detail="Target user not found.")
    if target["id"] == record.get("owner_id"):
        raise HTTPException(status_code=400, detail="Cannot share dataset with owner.")
    if request.permission not in ("view", "edit"):
        raise HTTPException(status_code=400, detail="Unsupported permission.")

    share = insight_history.create_dataset_share(
        dataset_id=dataset_id,
        workspace_id=record.get("workspace_id"),
        shared_by=current_user["id"],
        shared_with_user_id=target["id"],
        permission=request.permission,
    )
    insight_history.log_activity(
        record.get("workspace_id"),
        current_user["id"],
        "dataset.shared",
        "dataset",
        dataset_id,
        {
            "shared_with_user_id": target["id"],
            "shared_with_email": target["email"],
            "permission": request.permission,
        },
    )
    return {"message": "Dataset shared.", "share": share}


@app.get("/datasets/{dataset_id}/shares")
def list_dataset_shares(
    dataset_id: int,
    current_user=Depends(get_current_user),
):
    record = insight_history.get_insight(dataset_id)
    if record is None or record.get("kind") != "upload_analysis":
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    return {"items": insight_history.list_dataset_shares(dataset_id)}


@app.delete("/datasets/{dataset_id}/shares/{user_id}")
def revoke_dataset_share(
    dataset_id: int,
    user_id: int,
    current_user=Depends(current_writer),
):
    record = insight_history.get_insight(dataset_id)
    if record is None or record.get("kind") != "upload_analysis":
        raise HTTPException(status_code=404, detail="Dataset not found.")
    if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
        raise HTTPException(status_code=404, detail="Dataset not found.")
    removed = insight_history.delete_dataset_share(dataset_id, user_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Share not found.")
    insight_history.log_activity(
        record.get("workspace_id"),
        current_user["id"],
        "dataset.share_revoked",
        "dataset",
        dataset_id,
        {"shared_with_user_id": user_id},
    )
    return {"deleted": True}


@app.get("/shared")
def shared_with_me(
    limit: int = Query(default=50, ge=1, le=200),
    current_user=Depends(get_current_user),
):
    datasets = insight_history.list_shared_datasets_for_user(
        current_user["id"], limit=limit, offset=0
    )
    reports = insight_history.list_shared_reports_for_user(
        current_user["id"], limit=limit, offset=0
    )
    dashboards = insight_history.list_shared_dashboards_for_user(
        current_user["id"], limit=limit, offset=0
    )
    return {
        "datasets": datasets["items"],
        "reports": reports["items"],
        "dashboards": dashboards["items"],
    }


@app.get("/activity")
def my_activity(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user=Depends(get_current_user),
):
    ws_id = _workspace_id_for(current_user)
    return insight_history.list_workspace_activity(ws_id, limit=limit, offset=offset)


@app.get("/workspaces")
def list_workspaces(current_user=Depends(get_current_user)):
    if current_user["role"] == "admin":
        items = insight_history.list_all_workspaces()
    else:
        items = insight_history.list_workspaces_for_user(current_user["id"])
    return {"items": items}


@app.get("/workspaces/{workspace_id}/activity")
def workspace_activity(
    workspace_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user=Depends(get_current_user),
):
    _require_workspace_access(workspace_id, current_user, allow_admin=True)
    return insight_history.list_workspace_activity(workspace_id, limit=limit, offset=offset)


class DashboardCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    dataset_id: int | None = None


class DashboardUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    dataset_id: int | None = None
    clear_dataset: bool = False
    layout: dict | None = None
    filters: dict | None = None


class ChartCreateRequest(BaseModel):
    chart_type: str = Field(min_length=1, max_length=30)
    title: str = Field(min_length=1, max_length=120)
    x_key: str | None = Field(default=None, max_length=120)
    y_key: str | None = Field(default=None, max_length=120)
    aggregation: str = Field(default="sum", max_length=20)
    options: dict = Field(default_factory=dict)
    width: int = Field(default=1, ge=1, le=4)
    height: int = Field(default=1, ge=1, le=4)


class ChartUpdateRequest(BaseModel):
    chart_type: str | None = Field(default=None, min_length=1, max_length=30)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    x_key: str | None = Field(default=None, max_length=120)
    y_key: str | None = Field(default=None, max_length=120)
    aggregation: str | None = Field(default=None, max_length=20)
    options: dict | None = None
    width: int | None = Field(default=None, ge=1, le=4)
    height: int | None = Field(default=None, ge=1, le=4)
    position_index: int | None = Field(default=None, ge=0, le=500)


class DashboardLayoutRequest(BaseModel):
    items: list[dict] = Field(default_factory=list)
    layout: dict | None = None


class ChartDataRequest(BaseModel):
    chart_type: str
    x_key: str | None = None
    y_key: str | None = None
    aggregation: str = "sum"
    options: dict = Field(default_factory=dict)
    filters: dict = Field(default_factory=dict)
    dataset_id: int | None = None


def _get_dashboard_or_404(dashboard_id):
    d = dashboard_store.get_dashboard(dashboard_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    return d


def _can_view_dashboard(record, current_user):
    if current_user["role"] == "admin":
        return True
    if record.get("owner_id") == current_user["id"]:
        return True
    if insight_history.has_dashboard_share(record["id"], current_user["id"]):
        return True
    ws_id = record.get("workspace_id")
    return ws_id is not None and insight_history.is_workspace_member(ws_id, current_user["id"])


def _can_edit_dashboard(record, current_user):
    if current_user["role"] == "admin":
        return True
    if record.get("owner_id") == current_user["id"]:
        return True
    share = insight_history.get_dashboard_share(record["id"], current_user["id"])
    return bool(share and share.get("permission") == "edit")


def _require_dashboard_owner(dashboard_id, current_user):
    record = _get_dashboard_or_404(dashboard_id)
    if current_user["role"] != "admin" and record.get("owner_id") != current_user["id"]:
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    return record


def _require_dashboard_view(dashboard_id, current_user):
    record = _get_dashboard_or_404(dashboard_id)
    if not _can_view_dashboard(record, current_user):
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    return record


def _require_dashboard_edit(dashboard_id, current_user):
    record = _get_dashboard_or_404(dashboard_id)
    if not _can_view_dashboard(record, current_user):
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    if not _can_edit_dashboard(record, current_user):
        raise HTTPException(status_code=403, detail="You do not have permission to modify this dashboard.")
    return record


def _resolve_dataset_df(dataset_id, current_user, workspace_id):
    record = _get_stored_dataset(dataset_id, current_user)
    df = load_persisted_dataset(dataset_id)
    if df is None:
        raise HTTPException(status_code=400, detail="Dataset file is not available for dashboard charts. Please re-upload the dataset.")
    return record, df


def _load_dataset_for_dashboard(record, current_user):
    dataset_id = record.get("dataset_id")
    if dataset_id is None:
        raise HTTPException(status_code=400, detail="Select a dataset for this dashboard first.")
    ws_id = record.get("workspace_id")
    return _resolve_dataset_df(dataset_id, current_user, ws_id)


@app.post("/dashboards", status_code=201)
def create_dashboard(
    request: DashboardCreateRequest,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(current_writer),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    dataset_id = request.dataset_id
    if dataset_id is not None:
        _get_stored_dataset(dataset_id, current_user)
    dashboard = dashboard_store.create_dashboard(
        workspace_id=ws_id,
        owner_id=current_user["id"],
        name=request.name,
        description=request.description or "",
        dataset_id=dataset_id,
    )
    insight_history.log_activity(ws_id, current_user["id"], "dashboard.created", "dashboard", dashboard["id"], {"name": dashboard["name"]})
    return dashboard


@app.get("/dashboards")
def list_dashboards(
    workspace_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    return dashboard_store.list_dashboards(ws_id, limit=limit, offset=offset)


@app.get("/dashboards/{dashboard_id}")
def get_dashboard(dashboard_id: int, current_user=Depends(get_current_user)):
    return _require_dashboard_view(dashboard_id, current_user)


@app.patch("/dashboards/{dashboard_id}")
def update_dashboard(
    dashboard_id: int,
    request: DashboardUpdateRequest,
    current_user=Depends(current_writer),
):
    record = _require_dashboard_edit(dashboard_id, current_user)
    updates = {}
    if request.name is not None:
        updates["name"] = request.name
    if request.description is not None:
        updates["description"] = request.description
    if request.clear_dataset:
        updates["dataset_id"] = None
    elif request.dataset_id is not None:
        _get_stored_dataset(request.dataset_id, current_user)
        updates["dataset_id"] = request.dataset_id
    if request.layout is not None:
        updates["layout"] = request.layout
    if request.filters is not None:
        updates["filters"] = request.filters
    updated = dashboard_store.update_dashboard(dashboard_id, **updates)
    insight_history.log_activity(record.get("workspace_id"), current_user["id"], "dashboard.updated", "dashboard", dashboard_id, {"name": updated.get("name") if updated else None})
    return updated


@app.delete("/dashboards/{dashboard_id}")
def delete_dashboard(dashboard_id: int, current_user=Depends(current_writer)):
    record = _require_dashboard_owner(dashboard_id, current_user)
    ok = dashboard_store.delete_dashboard(dashboard_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    insight_history.log_activity(record.get("workspace_id"), current_user["id"], "dashboard.deleted", "dashboard", dashboard_id, {"name": record.get("name")})
    return {"deleted": True, "id": dashboard_id}


@app.post("/dashboards/{dashboard_id}/share")
def share_dashboard(
    dashboard_id: int,
    request: ShareReportRequest,
    current_user=Depends(current_writer),
):
    record = _require_dashboard_owner(dashboard_id, current_user)
    target = auth_db.get_user_by_email(request.email.strip().lower())
    if target is None:
        raise HTTPException(status_code=404, detail="Target user not found.")
    if target["id"] == record.get("owner_id"):
        raise HTTPException(status_code=400, detail="Cannot share dashboard with owner.")
    if request.permission not in ("view", "edit"):
        raise HTTPException(status_code=400, detail="Unsupported permission.")

    share = insight_history.create_dashboard_share(
        dashboard_id=dashboard_id,
        workspace_id=record.get("workspace_id"),
        shared_by=current_user["id"],
        shared_with_user_id=target["id"],
        permission=request.permission,
    )
    insight_history.log_activity(
        record.get("workspace_id"), current_user["id"], "dashboard.shared", "dashboard", dashboard_id,
        {"shared_with_user_id": target["id"], "shared_with_email": target["email"]},
    )
    return {"message": "Dashboard shared.", "share": share}


@app.get("/dashboards/{dashboard_id}/shares")
def list_dashboard_shares(dashboard_id: int, current_user=Depends(get_current_user)):
    _require_dashboard_owner(dashboard_id, current_user)
    return {"items": insight_history.list_dashboard_shares(dashboard_id)}


@app.delete("/dashboards/{dashboard_id}/shares/{user_id}")
def revoke_dashboard_share(
    dashboard_id: int,
    user_id: int,
    current_user=Depends(current_writer),
):
    record = _require_dashboard_owner(dashboard_id, current_user)
    removed = insight_history.delete_dashboard_share(dashboard_id, user_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Share not found.")
    insight_history.log_activity(
        record.get("workspace_id"), current_user["id"], "dashboard.share_revoked", "dashboard", dashboard_id,
        {"shared_with_user_id": user_id},
    )
    return {"deleted": True}


@app.post("/dashboards/{dashboard_id}/charts", status_code=201)
def add_dashboard_chart(
    dashboard_id: int,
    request: ChartCreateRequest,
    current_user=Depends(current_writer),
):
    record = _require_dashboard_edit(dashboard_id, current_user)
    chart_type = request.chart_type.lower().strip()
    agg = request.aggregation.lower().strip()
    if chart_type not in CHART_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported chart type.")
    if agg not in AGGREGATIONS:
        raise HTTPException(status_code=400, detail="Unsupported aggregation.")
    chart = dashboard_store.add_chart(
        dashboard_id=dashboard_id,
        chart_type=chart_type,
        title=request.title,
        x_key=request.x_key,
        y_key=request.y_key,
        aggregation=agg,
        options=request.options or {},
        width=request.width,
        height=request.height,
    )
    insight_history.log_activity(record.get("workspace_id"), current_user["id"], "dashboard.chart_added", "dashboard_chart", chart["id"], {"dashboard_id": dashboard_id})
    return chart


@app.patch("/dashboards/{dashboard_id}/charts/{chart_id}")
def update_dashboard_chart(
    dashboard_id: int,
    chart_id: int,
    request: ChartUpdateRequest,
    current_user=Depends(current_writer),
):
    record = _require_dashboard_edit(dashboard_id, current_user)
    existing = dashboard_store.get_chart(chart_id)
    if existing is None or existing.get("dashboard_id") != dashboard_id:
        raise HTTPException(status_code=404, detail="Chart not found.")
    updates = {}
    if request.chart_type is not None:
        ct = request.chart_type.lower().strip()
        if ct not in CHART_TYPES:
            raise HTTPException(status_code=400, detail="Unsupported chart type.")
        updates["chart_type"] = ct
    if request.title is not None:
        updates["title"] = request.title
    if request.x_key is not None:
        updates["x_key"] = request.x_key
    if request.y_key is not None:
        updates["y_key"] = request.y_key
    if request.aggregation is not None:
        agg = request.aggregation.lower().strip()
        if agg not in AGGREGATIONS:
            raise HTTPException(status_code=400, detail="Unsupported aggregation.")
        updates["aggregation"] = agg
    if request.options is not None:
        updates["options"] = request.options
    if request.width is not None:
        updates["width"] = request.width
    if request.height is not None:
        updates["height"] = request.height
    if request.position_index is not None:
        updates["position_index"] = request.position_index
    chart = dashboard_store.update_chart(chart_id, **updates)
    insight_history.log_activity(record.get("workspace_id"), current_user["id"], "dashboard.chart_updated", "dashboard_chart", chart_id, {"dashboard_id": dashboard_id})
    return chart


@app.delete("/dashboards/{dashboard_id}/charts/{chart_id}")
def delete_dashboard_chart(dashboard_id: int, chart_id: int, current_user=Depends(current_writer)):
    record = _require_dashboard_edit(dashboard_id, current_user)
    existing = dashboard_store.get_chart(chart_id)
    if existing is None or existing.get("dashboard_id") != dashboard_id:
        raise HTTPException(status_code=404, detail="Chart not found.")
    dashboard_store.delete_chart(chart_id)
    insight_history.log_activity(record.get("workspace_id"), current_user["id"], "dashboard.chart_deleted", "dashboard_chart", chart_id, {"dashboard_id": dashboard_id})
    return {"deleted": True, "id": chart_id}


@app.put("/dashboards/{dashboard_id}/layout")
def save_dashboard_layout(dashboard_id: int, request: DashboardLayoutRequest, current_user=Depends(current_writer)):
    record = _require_dashboard_edit(dashboard_id, current_user)
    if request.layout is not None:
        dashboard_store.update_dashboard(dashboard_id, layout=request.layout)
    dashboard = dashboard_store.replace_charts_layout(dashboard_id, request.items or [])
    insight_history.log_activity(record.get("workspace_id"), current_user["id"], "dashboard.layout_saved", "dashboard", dashboard_id, {})
    return dashboard


@app.get("/dashboards/{dashboard_id}/data")
def get_dashboard_data(dashboard_id: int, current_user=Depends(get_current_user)):
    record = _require_dashboard_view(dashboard_id, current_user)
    try:
        _, df = _load_dataset_for_dashboard(record, current_user)
    except HTTPException:
        charts = []
        for chart in record.get("charts", []):
            charts.append({**chart, "data": None, "error": "Dataset file is unavailable. Re-upload the dataset to compute charts."})
        return {"dashboard": record, "charts": charts, "filters_applied": record.get("filters") or {}, "columns": []}

    filters = record.get("filters") or {}
    try:
        filtered = apply_dashboard_filters(df, filters, allowed_columns=df.columns)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    charts = []
    for chart in record.get("charts", []):
        try:
            result = compute_chart_data(filtered, chart["chart_type"], chart.get("x_key"), chart.get("y_key"), chart.get("aggregation") or "sum", chart.get("options") or {})
            charts.append({**chart, **result, "error": None})
        except Exception as e:
            charts.append({**chart, "data": [] if chart.get("chart_type") != "kpi" else {"value": 0}, "error": str(e)})

    return {
        "dashboard": record,
        "charts": charts,
        "filters_applied": filters,
        "columns": infer_columns(df),
        "filter_options": collect_filter_options(df),
        "row_count": int(len(filtered)),
        "total_rows": int(len(df)),
    }


@app.post("/dashboards/chart-preview")
def preview_chart(
    request: ChartDataRequest,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    if request.dataset_id is None:
        raise HTTPException(status_code=400, detail="dataset_id is required.")
    _, df = _resolve_dataset_df(request.dataset_id, current_user, ws_id)
    try:
        filtered = apply_dashboard_filters(df, request.filters or {}, allowed_columns=df.columns)
        result = compute_chart_data(filtered, request.chart_type, request.x_key, request.y_key, request.aggregation, request.options or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"result": result, "row_count": int(len(filtered)), "total_rows": int(len(df))}


@app.get("/datasets/{dataset_id}/columns")
def get_dataset_columns(dataset_id: int, workspace_id: int | None = Query(default=None), current_user=Depends(get_current_user)):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    record, df = _resolve_dataset_df(dataset_id, current_user, ws_id)
    col_meta = infer_columns(df)
    return {
        "dataset_id": dataset_id,
        "filename": record.get("filename"),
        "columns": col_meta,
        "column_count": int(len(df.columns)),
        "row_count": int(len(df)),
        "missing_values": {item["name"]: item["missing_count"] for item in col_meta},
        "filter_options": collect_filter_options(df),
        "suggested_kpis": suggest_kpis(df),
    }


class TableQueryRequest(BaseModel):
    search: str = Field(default="", max_length=200)
    sort_by: str | None = Field(default=None, max_length=120)
    sort_dir: str = Field(default="asc", max_length=10)
    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=25, ge=1, le=100)
    columns: list[str] | None = None
    filters: dict = Field(default_factory=dict)
    group_by: str | list[str] | None = None
    value_column: str | None = Field(default=None, max_length=120)
    aggregation: str | None = Field(default=None, max_length=20)


@app.post("/datasets/{dataset_id}/table")
def get_dataset_table(
    dataset_id: int,
    request: TableQueryRequest | None = None,
    workspace_id: int | None = Query(default=None),
    current_user=Depends(get_current_user),
):
    ws_id = _resolve_workspace_id(current_user, workspace_id)
    record, df = _resolve_dataset_df(dataset_id, current_user, ws_id)
    req = request or TableQueryRequest()
    try:
        result = build_table_view(
            df,
            search=req.search,
            sort_by=req.sort_by,
            sort_dir=req.sort_dir,
            page=req.page,
            page_size=req.page_size,
            columns=req.columns,
            filters=req.filters,
            group_by=req.group_by,
            value_column=req.value_column,
            aggregation=req.aggregation,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {
        "dataset_id": dataset_id,
        "filename": record.get("filename"),
        "filter_options": collect_filter_options(df),
        **result,
    }


@app.get("/dashboards/{dashboard_id}/export")
def export_dashboard(
    dashboard_id: int,
    format: str = Query(default="pdf"),
    current_user=Depends(get_current_user),
):
    record = _require_dashboard_view(dashboard_id, current_user)
    data = get_dashboard_data(dashboard_id, current_user)
    fmt = (format or "pdf").lower()
    if fmt == "csv":
        rows = []
        for chart in data.get("charts", []):
            cdata = chart.get("data")
            if isinstance(cdata, list):
                for item in cdata:
                    rows.append({"chart": chart.get("title"), "chart_type": chart.get("chart_type"), "name": item.get("name") or item.get("x"), "value": item.get("value") if "value" in item else item.get("y")})
            elif isinstance(cdata, dict):
                rows.append({"chart": chart.get("title"), "chart_type": chart.get("chart_type"), "name": chart.get("y_key"), "value": cdata.get("value")})
        out = pd.DataFrame(rows)
        return Response(content=out.to_csv(index=False), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="dashboard_{dashboard_id}.csv"'})

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from io import BytesIO
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 40
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, y, f"Dashboard: {record.get('name','Dashboard')}"[:100])
    y -= 18
    c.setFont("Helvetica", 9)
    c.drawString(40, y, f"Generated: {datetime.now(timezone.utc).isoformat()}")
    y -= 14
    filters = (data.get("filters_applied") or {})
    c.drawString(40, y, f"Filters: {json.dumps(filters)[:140]}")
    y -= 20
    for chart in data.get("charts", []):
        if y < 100:
            c.showPage(); y = height - 40
        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, y, f"{chart.get('title','Chart')} ({chart.get('chart_type')})"[:120])
        y -= 14
        c.setFont("Helvetica", 9)
        cdata = chart.get("data")
        if chart.get("error"):
            c.drawString(50, y, f"Error: {str(chart.get('error'))[:120]}"); y -= 14; continue
        if isinstance(cdata, dict):
            c.drawString(50, y, f"Value: {cdata.get('value')}"); y -= 14
        elif isinstance(cdata, list):
            for item in cdata[:15]:
                if y < 60:
                    c.showPage(); y = height - 40; c.setFont("Helvetica", 9)
                label = item.get('name', item.get('x', ''))
                val = item.get('value', item.get('y', ''))
                c.drawString(50, y, f"- {str(label)[:50]}: {val}"[:120])
                y -= 12
        else:
            c.drawString(50, y, "No data"); y -= 12
        y -= 6
    c.save()
    return Response(content=buf.getvalue(), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="dashboard_{dashboard_id}.pdf"'})
