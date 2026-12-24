import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { CalendarClock, Play, Plus, RefreshCw, Trash2 } from "lucide-react";
import {
  createAlertRule,
  createReportSchedule,
  deleteAlertRule,
  deleteReportSchedule,
  evaluateAlertRules,
  listAlertRules,
  listDatasets,
  listReportSchedules,
  runReportScheduleNow,
  updateAlertRule,
  updateReportSchedule,
} from "../api";
import { useAuth } from "../auth/authContext";
import "../styles/Workspace.css";

const DEFAULT_SCHEDULE = {
  name: "",
  dataset_id: "",
  report_title: "",
  schedule_type: "daily",
  hour_utc: 9,
  minute_utc: 0,
  weekday_utc: 0,
  day_of_month: 1,
  format: "pdf",
  kpis_text: "",
  email_delivery: false,
  recipients_text: "",
  is_enabled: true,
};

const DEFAULT_RULE = {
  name: "",
  dataset_id: "",
  column_name: "",
  condition: "lt",
  threshold: 0,
  is_enabled: true,
};

export default function SchedulesPage() {
  const { token } = useAuth();
  const [datasets, setDatasets] = useState([]);
  const [schedules, setSchedules] = useState([]);
  const [rules, setRules] = useState([]);
  const [scheduleForm, setScheduleForm] = useState(DEFAULT_SCHEDULE);
  const [ruleForm, setRuleForm] = useState(DEFAULT_RULE);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const datasetOptions = useMemo(() => datasets.map((d) => ({ id: d.id, label: d.filename || d.id })), [datasets]);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError("");
    try {
      const [dsRes, schedRes, rulesRes] = await Promise.all([
        listDatasets(token, { page: 1, pageSize: 100 }),
        listReportSchedules(token),
        listAlertRules(token),
      ]);
      const ds = Array.isArray(dsRes?.items) ? dsRes.items : [];
      setDatasets(ds);
      setSchedules(Array.isArray(schedRes?.items) ? schedRes.items : []);
      setRules(Array.isArray(rulesRes?.items) ? rulesRes.items : []);
      setScheduleForm((p) => ({ ...p, dataset_id: p.dataset_id || ds[0]?.id || "" }));
      setRuleForm((p) => ({ ...p, dataset_id: p.dataset_id || ds[0]?.id || "" }));
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to load automation data.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { queueMicrotask(load); }, [load]);

  const onCreateSchedule = async (e) => {
    e.preventDefault();
    setBusy("create-schedule"); setError(""); setMessage("");
    try {
      const payload = {
        name: scheduleForm.name.trim(),
        dataset_id: scheduleForm.dataset_id,
        report_title: scheduleForm.report_title.trim() || undefined,
        schedule_type: scheduleForm.schedule_type,
        hour_utc: Number(scheduleForm.hour_utc),
        minute_utc: Number(scheduleForm.minute_utc),
        weekday_utc: scheduleForm.schedule_type === "weekly" ? Number(scheduleForm.weekday_utc) : null,
        day_of_month: scheduleForm.schedule_type === "monthly" ? Number(scheduleForm.day_of_month) : null,
        format: scheduleForm.format,
        kpis: scheduleForm.kpis_text.split(",").map((s) => s.trim()).filter(Boolean),
        email_delivery: Boolean(scheduleForm.email_delivery),
        recipients: scheduleForm.recipients_text.split(",").map((s) => s.trim()).filter(Boolean),
        is_enabled: Boolean(scheduleForm.is_enabled),
        filters: {},
      };
      await createReportSchedule(token, payload);
      setScheduleForm((p) => ({ ...DEFAULT_SCHEDULE, dataset_id: p.dataset_id }));
      setMessage("Report schedule created.");
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to create schedule.");
    } finally {
      setBusy("");
    }
  };

  const onCreateRule = async (e) => {
    e.preventDefault();
    setBusy("create-rule"); setError(""); setMessage("");
    try {
      const payload = {
        ...ruleForm,
        name: ruleForm.name.trim(),
        column_name: ruleForm.column_name.trim(),
        threshold: Number(ruleForm.threshold),
      };
      const res = await createAlertRule(token, payload);
      const triggered = res?.evaluation?.triggered_count || 0;
      setRuleForm((p) => ({ ...DEFAULT_RULE, dataset_id: p.dataset_id }));
      setMessage(`Alert rule created.${triggered ? ` Triggered ${triggered} notification(s) on evaluation.` : ""}`);
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to create alert rule.");
    } finally {
      setBusy("");
    }
  };

  const runNow = async (id) => {
    setBusy(`run-${id}`); setError(""); setMessage("");
    try {
      const res = await runReportScheduleNow(token, id);
      setMessage(`Schedule ran successfully. Report #${res?.report_id || "?"} generated.`);
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to run schedule.");
    } finally { setBusy(""); }
  };

  const toggleSchedule = async (s) => {
    setBusy(`sched-${s.id}`); setError("");
    try { await updateReportSchedule(token, s.id, { is_enabled: !s.is_enabled }); await load(); }
    catch (err) { setError(err?.response?.data?.detail || err?.message || "Failed to update schedule."); }
    finally { setBusy(""); }
  };

  const removeSchedule = async (id) => {
    setBusy(`del-sched-${id}`); setError("");
    try { await deleteReportSchedule(token, id); await load(); }
    catch (err) { setError(err?.response?.data?.detail || err?.message || "Failed to delete schedule."); }
    finally { setBusy(""); }
  };

  const toggleRule = async (r) => {
    setBusy(`rule-${r.id}`); setError("");
    try { await updateAlertRule(token, r.id, { is_enabled: !r.is_enabled }); await load(); }
    catch (err) { setError(err?.response?.data?.detail || err?.message || "Failed to update alert rule."); }
    finally { setBusy(""); }
  };

  const removeRule = async (id) => {
    setBusy(`del-rule-${id}`); setError("");
    try { await deleteAlertRule(token, id); await load(); }
    catch (err) { setError(err?.response?.data?.detail || err?.message || "Failed to delete alert rule."); }
    finally { setBusy(""); }
  };

  const evalRules = async () => {
    setBusy("eval-rules"); setError(""); setMessage("");
    try {
      const res = await evaluateAlertRules(token);
      setMessage(`Evaluated ${res?.evaluated || 0} rule(s); triggered ${res?.triggered_count || 0}.`);
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to evaluate rules.");
    } finally { setBusy(""); }
  };

  return (
    <main className="workspace-page">
      <header className="workspace-header">
        <div>
          <p className="eyebrow">Automation</p>
          <h1><CalendarClock size={22} style={{ verticalAlign: "middle" }} /> Scheduled Reports & Alerts</h1>
          <p className="muted">Configure recurring report generation and KPI alert rules using persisted workspace datasets.</p>
        </div>
        <div className="workspace-header-actions">
          <Link className="secondary-btn" to="/">Dashboard</Link>
          <Link className="secondary-btn" to="/notifications">Notifications</Link>
          <button className="secondary-btn" type="button" onClick={load} disabled={loading}><RefreshCw size={14} /> Refresh</button>
        </div>
      </header>

      {error && <div className="workspace-alert error">{error}</div>}
      {message && <div className="workspace-alert success">{message}</div>}

      <section className="workspace-card">
        <div className="workspace-card-header">
          <h2>Create Report Schedule</h2>
        </div>
        <form className="workspace-form" onSubmit={onCreateSchedule}>
          <label>Schedule name<input value={scheduleForm.name} onChange={(e) => setScheduleForm((p) => ({ ...p, name: e.target.value }))} required /></label>
          <label>Dataset
            <select value={scheduleForm.dataset_id} onChange={(e) => setScheduleForm((p) => ({ ...p, dataset_id: e.target.value }))} required>
              <option value="">Select dataset</option>
              {datasetOptions.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
            </select>
          </label>
          <label>Report title (optional)<input value={scheduleForm.report_title} onChange={(e) => setScheduleForm((p) => ({ ...p, report_title: e.target.value }))} /></label>
          <label>Frequency
            <select value={scheduleForm.schedule_type} onChange={(e) => setScheduleForm((p) => ({ ...p, schedule_type: e.target.value }))}>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
              <option value="monthly">Monthly</option>
            </select>
          </label>
          <label>Hour (UTC)<input type="number" min="0" max="23" value={scheduleForm.hour_utc} onChange={(e) => setScheduleForm((p) => ({ ...p, hour_utc: e.target.value }))} /></label>
          <label>Minute (UTC)<input type="number" min="0" max="59" value={scheduleForm.minute_utc} onChange={(e) => setScheduleForm((p) => ({ ...p, minute_utc: e.target.value }))} /></label>
          {scheduleForm.schedule_type === "weekly" && (
            <label>Weekday (Mon=0..Sun=6)<input type="number" min="0" max="6" value={scheduleForm.weekday_utc} onChange={(e) => setScheduleForm((p) => ({ ...p, weekday_utc: e.target.value }))} /></label>
          )}
          {scheduleForm.schedule_type === "monthly" && (
            <label>Day of month (1-28)<input type="number" min="1" max="28" value={scheduleForm.day_of_month} onChange={(e) => setScheduleForm((p) => ({ ...p, day_of_month: e.target.value }))} /></label>
          )}
          <label>Format
            <select value={scheduleForm.format} onChange={(e) => setScheduleForm((p) => ({ ...p, format: e.target.value }))}>
              <option value="pdf">PDF</option>
              <option value="excel">Excel</option>
            </select>
          </label>
          <label>KPIs (comma-separated, optional)<input value={scheduleForm.kpis_text} onChange={(e) => setScheduleForm((p) => ({ ...p, kpis_text: e.target.value }))} placeholder="Revenue, Profit" /></label>
          <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input type="checkbox" checked={scheduleForm.email_delivery} onChange={(e) => setScheduleForm((p) => ({ ...p, email_delivery: e.target.checked }))} />
            Email delivery (optional; falls back to in-app if SMTP not configured)
          </label>
          <label>Recipients (comma-separated emails)<input value={scheduleForm.recipients_text} onChange={(e) => setScheduleForm((p) => ({ ...p, recipients_text: e.target.value }))} placeholder="ops@example.com" /></label>
          <button className="primary-btn" type="submit" disabled={busy === "create-schedule"}><Plus size={14} /> {busy === "create-schedule" ? "Creating..." : "Create schedule"}</button>
        </form>
      </section>

      <section className="workspace-card">
        <div className="workspace-card-header">
          <h2>Report Schedules ({schedules.length})</h2>
        </div>
        <div className="workspace-list">
          {schedules.map((s) => (
            <article key={s.id} className="workspace-list-item">
              <div>
                <strong>{s.name}</strong> <span className="workspace-badge">{s.schedule_type}</span> <span className="workspace-badge">{s.format}</span> {s.is_enabled ? <span className="workspace-badge">enabled</span> : <span className="workspace-badge">disabled</span>}
                <p className="muted small">Dataset: {s.dataset_id} · Next: {s.next_run_at || "n/a"} · Last: {s.last_run_at || "never"} {s.last_status ? `(${s.last_status})` : ""}</p>
                {s.last_error ? <p className="muted small">Last error: {s.last_error}</p> : null}
                {s.email_delivery ? <p className="muted small">Email: {Array.isArray(s.recipients) ? s.recipients.join(", ") : ""}</p> : <p className="muted small">Email delivery: off (in-app notifications)</p>}
              </div>
              <div className="workspace-inline-actions">
                <button className="secondary-btn" type="button" onClick={() => runNow(s.id)} disabled={busy === `run-${s.id}`}><Play size={14} /> Run now</button>
                <button className="secondary-btn" type="button" onClick={() => toggleSchedule(s)} disabled={busy === `sched-${s.id}`}>{s.is_enabled ? "Disable" : "Enable"}</button>
                <button className="secondary-btn danger" type="button" onClick={() => removeSchedule(s.id)} disabled={busy === `del-sched-${s.id}`}><Trash2 size={14} /> Delete</button>
              </div>
            </article>
          ))}
          {!loading && schedules.length === 0 && <p className="muted">No report schedules configured.</p>}
        </div>
      </section>

      <section className="workspace-card">
        <div className="workspace-card-header">
          <h2>Create KPI Alert Rule</h2>
          <div className="workspace-inline-actions">
            <button className="secondary-btn" type="button" onClick={evalRules} disabled={busy === "eval-rules"}>{busy === "eval-rules" ? "Evaluating..." : "Evaluate rules now"}</button>
          </div>
        </div>
        <form className="workspace-form" onSubmit={onCreateRule}>
          <label>Rule name<input value={ruleForm.name} onChange={(e) => setRuleForm((p) => ({ ...p, name: e.target.value }))} required /></label>
          <label>Dataset
            <select value={ruleForm.dataset_id} onChange={(e) => setRuleForm((p) => ({ ...p, dataset_id: e.target.value }))} required>
              <option value="">Select dataset</option>
              {datasetOptions.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
            </select>
          </label>
          <label>Numeric column name<input value={ruleForm.column_name} onChange={(e) => setRuleForm((p) => ({ ...p, column_name: e.target.value }))} placeholder="Revenue" required /></label>
          <label>Condition
            <select value={ruleForm.condition} onChange={(e) => setRuleForm((p) => ({ ...p, condition: e.target.value }))}>
              <option value="gt">Greater than threshold</option>
              <option value="gte">Greater than or equal</option>
              <option value="lt">Less than threshold</option>
              <option value="lte">Less than or equal</option>
              <option value="eq">Equal to threshold</option>
              <option value="pct_increase_gt">% increase greater than</option>
              <option value="pct_decrease_gt">% decrease greater than</option>
              <option value="pct_change_gt">% change greater than (abs)</option>
            </select>
          </label>
          <label>Threshold<input type="number" step="any" value={ruleForm.threshold} onChange={(e) => setRuleForm((p) => ({ ...p, threshold: e.target.value }))} required /></label>
          <button className="primary-btn" type="submit" disabled={busy === "create-rule"}><Plus size={14} /> {busy === "create-rule" ? "Creating..." : "Create alert rule"}</button>
        </form>
        <p className="muted small" style={{ marginTop: 10 }}>Percent-change rules compare the latest observed metric to the previously stored metric for the same rule. Rules evaluate on dataset upload and via manual/scheduled checks.</p>
      </section>

      <section className="workspace-card">
        <div className="workspace-card-header">
          <h2>Alert Rules ({rules.length})</h2>
        </div>
        <div className="workspace-list">
          {rules.map((r) => (
            <article key={r.id} className="workspace-list-item">
              <div>
                <strong>{r.name}</strong> <span className="workspace-badge">{r.condition}</span> {r.is_enabled ? <span className="workspace-badge">enabled</span> : <span className="workspace-badge">disabled</span>}
                <p className="muted small">Dataset: {r.dataset_id} · Column: {r.column_name} · Threshold: {r.threshold}</p>
                <p className="muted small">Last metric: {r.last_metric ?? "n/a"} · Last triggered: {r.last_triggered_at || "never"}</p>
              </div>
              <div className="workspace-inline-actions">
                <button className="secondary-btn" type="button" onClick={() => toggleRule(r)} disabled={busy === `rule-${r.id}`}>{r.is_enabled ? "Disable" : "Enable"}</button>
                <button className="secondary-btn danger" type="button" onClick={() => removeRule(r.id)} disabled={busy === `del-rule-${r.id}`}><Trash2 size={14} /> Delete</button>
              </div>
            </article>
          ))}
          {!loading && rules.length === 0 && <p className="muted">No alert rules configured.</p>}
        </div>
      </section>
    </main>
  );
}
