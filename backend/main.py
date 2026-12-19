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
from ai_assistant import answer_question
from analytics import generate_analysis, compare_sales
from anomaly_detection import detect_anomalies, detect_trend_anomalies
from data_processing import (
    MAX_UPLOAD_BYTES,
    UploadTooLarge,
    clean_dataset,
    load_dataset,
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


@app.post("/ask")
async def ask_question(
    request: ChatRequest,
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
        history = [m.model_dump() for m in (request.history or [])][-10:]
        answer = answer_question(
            state.df,
            request.question,
            insights=state.insights,
            history=history,
        )

        return {
            "question": request.question,
            "answer": answer,
            "context_used": bool(state.insights),
        }

    except HTTPException:
        raise

    except Exception:
        logger.exception("Question answering failed")
        raise HTTPException(
            status_code=500,
            detail="Unable to answer the question right now."
        )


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
    return {"datasets": datasets["items"], "reports": reports["items"]}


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
