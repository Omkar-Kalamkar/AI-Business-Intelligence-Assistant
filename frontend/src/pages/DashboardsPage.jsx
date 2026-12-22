import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  BarChart, Bar, LineChart, Line, PieChart, Pie, Cell, AreaChart, Area,
  ScatterChart, Scatter, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend
} from "recharts";
import { Plus, Save, Trash2, Pencil, LayoutDashboard, Download, RefreshCw, X, Filter, Share2 } from "lucide-react";

import { canWrite as canWriteRole, useAuth } from "../auth/authContext";
import {
  listDashboards, createDashboard, updateDashboard, deleteDashboardApi,
  listDatasets, getDatasetColumns, addDashboardChart, updateDashboardChart, deleteDashboardChart,
  getDashboardData, saveDashboardLayout, exportDashboard, getApiError,
  shareDashboard, listDashboardShares, revokeDashboardShare
} from "../api";
import { formatTimestamp, number } from "../format";
import DatasetTable from "../components/DatasetTable";

const COLORS = ["#6366f1","#06b6d4","#f59e0b","#10b981","#ec4899","#8b5cf6","#14b8a6","#f97316"];
const CHART_TYPES = [
  { value: "bar", label: "Bar chart" },
  { value: "line", label: "Line chart" },
  { value: "pie", label: "Pie chart" },
  { value: "donut", label: "Donut chart" },
  { value: "area", label: "Area chart" },
  { value: "scatter", label: "Scatter plot" },
  { value: "histogram", label: "Histogram" },
  { value: "kpi", label: "KPI card" },
];
const AGGS = ["sum","average","count","min","max"];

const emptyChart = { chart_type: "bar", title: "", x_key: "", y_key: "", aggregation: "sum", width: 1, height: 1 };

function fmtValue(v) {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  if (Math.abs(n) >= 1000) return number(n);
  return String(Math.round(n * 100) / 100);
}

function ChartRenderer({ chart }) {
  const type = chart.chart_type;
  const data = chart.data;
  const err = chart.error;
  if (err) return <p className="muted-note" role="alert">{err}</p>;
  if (type === "kpi") {
    const val = data?.value ?? 0;
    return <div className="kpi-card-value" aria-label={`${chart.title} value`}>{fmtValue(val)}</div>;
  }
  if (!Array.isArray(data) || data.length === 0) return <p className="muted-note">No data for current filters/config.</p>;

  if (type === "scatter") {
    return (
      <ResponsiveContainer width="100%" height={260}>
        <ScatterChart margin={{ top: 10, right: 20, bottom: 10, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="x" name={chart.x_key || "X"} type="number" />
          <YAxis dataKey="y" name={chart.y_key || "Y"} type="number" />
          <Tooltip cursor={{ strokeDasharray: '3 3' }} />
          <Scatter data={data} fill="#6366f1" />
        </ScatterChart>
      </ResponsiveContainer>
    );
  }

  if (type === "pie" || type === "donut") {
    const inner = type === "donut" ? 55 : 0;
    return (
      <ResponsiveContainer width="100%" height={260}>
        <PieChart>
          <Pie data={data} dataKey="value" nameKey="name" outerRadius={90} innerRadius={inner} label>
            {data.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
          </Pie>
          <Tooltip formatter={(v) => fmtValue(v)} />
          <Legend />
        </PieChart>
      </ResponsiveContainer>
    );
  }

  if (type === "line") {
    return (
      <ResponsiveContainer width="100%" height={260}>
        <LineChart data={data} margin={{ top: 10, right: 20, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="name" />
          <YAxis />
          <Tooltip formatter={(v) => fmtValue(v)} />
          <Line type="monotone" dataKey="value" stroke="#6366f1" strokeWidth={2} dot={false} />
        </LineChart>
      </ResponsiveContainer>
    );
  }

  if (type === "area") {
    return (
      <ResponsiveContainer width="100%" height={260}>
        <AreaChart data={data} margin={{ top: 10, right: 20, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="name" />
          <YAxis />
          <Tooltip formatter={(v) => fmtValue(v)} />
          <Area type="monotone" dataKey="value" stroke="#6366f1" fill="#c7d2fe" />
        </AreaChart>
      </ResponsiveContainer>
    );
  }

  return (
    <ResponsiveContainer width="100%" height={260}>
      <BarChart data={data} margin={{ top: 10, right: 20, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" />
        <XAxis dataKey="name" />
        <YAxis />
        <Tooltip formatter={(v) => fmtValue(v)} />
        <Bar dataKey="value" fill="#6366f1" radius={[6,6,0,0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

export default function DashboardsPage() {
  const auth = useAuth();
  const user = auth?.user;
  const canWrite = canWriteRole(user);

  const [dashboards, setDashboards] = useState([]);
  const [datasets, setDatasets] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [dashboard, setDashboard] = useState(null);
  const [dashboardData, setDashboardData] = useState(null);
  const [columnsMeta, setColumnsMeta] = useState(null);
  const [shares, setShares] = useState([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [createForm, setCreateForm] = useState({ name: "", description: "", dataset_id: "" });
  const [chartForm, setChartForm] = useState(emptyChart);
  const [editingChartId, setEditingChartId] = useState(null);
  const [filterDraft, setFilterDraft] = useState({ date_from: "", date_to: "", categories: {} });
  const [shareForm, setShareForm] = useState({ email: "", permission: "view" });

  const loadDashboards = useCallback(async () => {
    const res = await listDashboards();
    const items = res.data?.items || [];
    setDashboards(items);
    return items;
  }, []);

  const loadDatasets = useCallback(async () => {
    const res = await listDatasets();
    setDatasets(res.data?.items || []);
  }, []);

  const loadDashboardData = useCallback(async (id) => {
    if (!id) return;
    const res = await getDashboardData(id);
    const nextDashboard = res.data?.dashboard || null;
    const filters = nextDashboard?.filters || {};
    const categories = {};
    (filters.categories || []).forEach((item) => {
      categories[item.column] = item.values || [];
    });
    setDashboardData(res.data);
    setDashboard(nextDashboard);
    try {
      const shareRes = await listDashboardShares(id);
      setShares(shareRes.data?.items || []);
    } catch {
      setShares([]);
    }
    setFilterDraft({
      date_from: filters.date_from || "",
      date_to: filters.date_to || "",
      date_column: filters.date_column || "",
      categories,
    });
  }, []);

  useEffect(() => {
    (async () => {
      setLoading(true); setError("");
      try {
        const [items] = await Promise.all([loadDashboards(), loadDatasets()]);
        if (items.length > 0) setSelectedId((cur) => cur || items[0].id);
      } catch (e) { setError(getApiError(e, "Unable to load dashboards.")); }
      finally { setLoading(false); }
    })();
  }, [loadDashboards, loadDatasets]);

  useEffect(() => {
    (async () => {
      setLoading(true); setError("");
      try { await loadDashboardData(selectedId); } catch (e) { setError(getApiError(e, "Unable to load dashboard.")); }
      finally { setLoading(false); }
    })();
  }, [selectedId, loadDashboardData]);

  useEffect(() => {
    (async () => {
      const dsId = dashboard?.dataset_id;
      if (!dsId) { setColumnsMeta(null); return; }
      try {
        const res = await getDatasetColumns(dsId);
        setColumnsMeta(res.data);
      } catch {
        setColumnsMeta(null);
      }
    })();
  }, [dashboard?.dataset_id]);

  const columns = columnsMeta?.columns || dashboardData?.columns || [];
  const filterOptions = columnsMeta?.filter_options || dashboardData?.filter_options || [];

  const onCreate = async (e) => {
    e.preventDefault();
    if (!canWrite) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const payload = { name: createForm.name, description: createForm.description, dataset_id: createForm.dataset_id ? Number(createForm.dataset_id) : null };
      const res = await createDashboard(payload);
      setCreateForm({ name: "", description: "", dataset_id: "" });
      await loadDashboards();
      setSelectedId(res.data.id);
      setNotice("Dashboard created.");
    } catch (e2) { setError(getApiError(e2, "Unable to create dashboard.")); }
    finally { setBusy(false); }
  };

  const onRename = async () => {
    if (!dashboard || !canWrite) return;
    const name = window.prompt("Dashboard name", dashboard.name);
    if (!name || !name.trim()) return;
    setBusy(true); setError("");
    try { await updateDashboard(dashboard.id, { name: name.trim() }); await loadDashboards(); await loadDashboardData(dashboard.id); setNotice("Dashboard renamed."); }
    catch (e) { setError(getApiError(e, "Unable to rename dashboard.")); }
    finally { setBusy(false); }
  };

  const onDeleteDashboard = async () => {
    if (!dashboard || !canWrite) return;
    if (!window.confirm(`Delete dashboard "${dashboard.name}"? This cannot be undone.`)) return;
    setBusy(true); setError("");
    try {
      await deleteDashboardApi(dashboard.id);
      const items = await loadDashboards();
      setSelectedId(items[0]?.id || null);
      setDashboard(null); setDashboardData(null); setShares([]);
      setNotice("Dashboard deleted.");
    } catch (e) { setError(getApiError(e, "Unable to delete dashboard.")); }
    finally { setBusy(false); }
  };

  const onShareDashboard = async (e) => {
    e.preventDefault();
    if (!dashboard || !canWrite) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await shareDashboard(dashboard.id, shareForm);
      setShareForm({ email: "", permission: "view" });
      const res = await listDashboardShares(dashboard.id);
      setShares(res.data?.items || []);
      setNotice("Dashboard shared.");
    } catch (e2) { setError(getApiError(e2, "Unable to share dashboard.")); }
    finally { setBusy(false); }
  };

  const onRevokeShare = async (userId) => {
    if (!dashboard || !canWrite) return;
    setBusy(true); setError("");
    try {
      await revokeDashboardShare(dashboard.id, userId);
      const res = await listDashboardShares(dashboard.id);
      setShares(res.data?.items || []);
      setNotice("Share revoked.");
    } catch (e) { setError(getApiError(e, "Unable to revoke share.")); }
    finally { setBusy(false); }
  };

  const onDatasetChange = async (datasetId) => {
    if (!dashboard || !canWrite) return;
    setBusy(true); setError("");
    const payload = datasetId ? { dataset_id: Number(datasetId) } : { clear_dataset: true };
    try { await updateDashboard(dashboard.id, payload); await loadDashboardData(dashboard.id); await loadDashboards(); }
    catch (e) { setError(getApiError(e, "Unable to update dataset.")); }
    finally { setBusy(false); }
  };

  const resetChartForm = () => { setChartForm(emptyChart); setEditingChartId(null); };

  const onSubmitChart = async (e) => {
    e.preventDefault();
    if (!dashboard || !canWrite) return;
    setBusy(true); setError(""); setNotice("");
    const payload = { ...chartForm, x_key: chartForm.x_key || null, y_key: chartForm.y_key || null };
    if (!payload.title.trim()) { setError("Chart title is required."); setBusy(false); return; }
    try {
      if (editingChartId) await updateDashboardChart(dashboard.id, editingChartId, payload);
      else await addDashboardChart(dashboard.id, payload);
      resetChartForm();
      await loadDashboardData(dashboard.id);
      setNotice(editingChartId ? "Chart updated." : "Chart added.");
    } catch (e2) { setError(getApiError(e2, "Unable to save chart.")); }
    finally { setBusy(false); }
  };

  const onEditChart = (chart) => {
    setEditingChartId(chart.id);
    setChartForm({
      chart_type: chart.chart_type || "bar",
      title: chart.title || "",
      x_key: chart.x_key || "",
      y_key: chart.y_key || "",
      aggregation: chart.aggregation || "sum",
      width: chart.width || 1,
      height: chart.height || 1,
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const onDeleteChart = async (chartId) => {
    if (!dashboard || !canWrite) return;
    if (!window.confirm("Remove this chart?")) return;
    setBusy(true); setError("");
    try { await deleteDashboardChart(dashboard.id, chartId); await loadDashboardData(dashboard.id); }
    catch (e) { setError(getApiError(e, "Unable to delete chart.")); }
    finally { setBusy(false); }
  };

  const onLayoutChange = async (chartId, patch) => {
    if (!dashboard || !canWrite) return;
    setBusy(true); setError("");
    try { await updateDashboardChart(dashboard.id, chartId, patch); await loadDashboardData(dashboard.id); }
    catch (e) { setError(getApiError(e, "Unable to update layout.")); }
    finally { setBusy(false); }
  };

  const moveChart = async (chartId, dir) => {
    if (!dashboardData?.dashboard?.charts) return;
    const charts = [...dashboardData.dashboard.charts].sort((a,b)=> (a.position_index??0)-(b.position_index??0) || a.id-b.id);
    const idx = charts.findIndex(c => c.id === chartId);
    const swap = idx + dir;
    if (idx < 0 || swap < 0 || swap >= charts.length) return;
    const items = charts.map((c, i) => ({ id: c.id, position_index: i, width: c.width || 1, height: c.height || 1 }));
    const tmp = items[idx].position_index; items[idx].position_index = items[swap].position_index; items[swap].position_index = tmp;
    setBusy(true); setError("");
    try { await saveDashboardLayout(dashboard.id, { items }); await loadDashboardData(dashboard.id); }
    catch (e) { setError(getApiError(e, "Unable to reorder charts.")); }
    finally { setBusy(false); }
  };

  const applyFilters = async () => {
    if (!dashboard || !canWrite) return;
    setBusy(true); setError("");
    try {
      const categories = Object.entries(filterDraft.categories || {})
        .filter(([, vals]) => Array.isArray(vals) && vals.length > 0)
        .map(([column, values]) => ({ column, values }));
      const filters = { ...dashboard.filters, date_from: filterDraft.date_from || null, date_to: filterDraft.date_to || null, categories };
      if (filterDraft.date_column) filters.date_column = filterDraft.date_column;
      await updateDashboard(dashboard.id, { filters });
      await loadDashboardData(dashboard.id);
      setNotice("Filters applied.");
    } catch (e) { setError(getApiError(e, "Unable to apply filters.")); }
    finally { setBusy(false); }
  };

  const clearFilters = async () => {
    if (!dashboard || !canWrite) return;
    setBusy(true); setError("");
    try { await updateDashboard(dashboard.id, { filters: {} }); await loadDashboardData(dashboard.id); setNotice("Filters cleared."); }
    catch (e) { setError(getApiError(e, "Unable to clear filters.")); }
    finally { setBusy(false); }
  };

  const onExport = async (fmt) => {
    if (!dashboard) return;
    setBusy(true); setError("");
    try { await exportDashboard(dashboard.id, fmt); }
    catch (e) { setError(getApiError(e, "Unable to export dashboard.")); }
    finally { setBusy(false); }
  };

  const charts = (dashboardData?.charts || []).slice().sort((a,b)=> (a.position_index??0)-(b.position_index??0) || a.id-b.id);

  const kpiSuggestions = columnsMeta?.suggested_kpis || [];
  const addSuggestedKpi = async (kpi) => {
    if (!dashboard || !canWrite) return;
    setBusy(true); setError("");
    try {
      await addDashboardChart(dashboard.id, { chart_type: 'kpi', title: kpi.label, x_key: null, y_key: kpi.column, aggregation: kpi.aggregation || 'sum', options: { format: kpi.format || 'number' }, width: 1, height: 1 });
      await loadDashboardData(dashboard.id);
    } catch (e) { setError(getApiError(e, "Unable to add KPI.")); }
    finally { setBusy(false); }
  };

  return (
    <div className="main-content" style={{ padding: 24 }}>
      <div className="page-header" style={{ display: 'flex', justifyContent: 'space-between', gap: 16, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        <div>
          <p className="eyebrow">Analytics workspace</p>
          <h1 style={{ display: 'flex', alignItems: 'center', gap: 10 }}><LayoutDashboard size={28} /> Dashboards</h1>
          <p className="muted-note">Build interactive dashboards from your uploaded datasets.</p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <Link className="secondary-button" to="/">Back to dashboard</Link>
          {dashboard && <button className="secondary-button" onClick={() => onExport('pdf')} disabled={busy}><Download size={16} /> Export PDF</button>}
          {dashboard && <button className="secondary-button" onClick={() => onExport('csv')} disabled={busy}><Download size={16} /> Export CSV</button>}
        </div>
      </div>

      {error && <div className="status-banner status-banner-error" role="alert"><p>{error}</p></div>}
      {notice && <div className="status-banner" style={{ background: '#ecfdf5', color: '#065f46' }}><p>{notice}</p></div>}
      {loading && <p className="muted-note">Loading...</p>}

      <div style={{ display: 'grid', gridTemplateColumns: '300px minmax(0,1fr)', gap: 20, alignItems: 'start' }}>
        <div className="chart-card">
          <h3>My dashboards</h3>
          {dashboards.length === 0 ? <p className="muted-note">No dashboards yet.</p> : (
            <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: 8 }}>
              {dashboards.map((d) => (
                <li key={d.id}>
                  <button className={`nav-item ${selectedId === d.id ? 'active' : ''}`} style={{ width: '100%', justifyContent: 'space-between' }} onClick={() => setSelectedId(d.id)}>
                    <span style={{ textAlign: 'left' }}>
                      <strong style={{ display: 'block' }}>{d.name}</strong>
                      <span className="muted-note" style={{ fontSize: 12 }}>{d.dataset_filename || 'No dataset'}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          {canWrite && (
            <form onSubmit={onCreate} style={{ marginTop: 16, display: 'grid', gap: 8 }}>
              <h4>Create dashboard</h4>
              <input className="field-input" placeholder="Dashboard name" value={createForm.name} onChange={(e)=>setCreateForm({...createForm,name:e.target.value})} required />
              <input className="field-input" placeholder="Description (optional)" value={createForm.description} onChange={(e)=>setCreateForm({...createForm,description:e.target.value})} />
              <select className="field-input" value={createForm.dataset_id} onChange={(e)=>setCreateForm({...createForm,dataset_id:e.target.value})}>
                <option value="">Select dataset (optional)</option>
                {datasets.map((ds) => <option key={ds.id} value={ds.id}>{ds.filename} (#{ds.id})</option>)}
              </select>
              <button className="upload-button" type="submit" disabled={busy}><Plus size={16} /> Create</button>
            </form>
          )}
        </div>

        <div style={{ display: 'grid', gap: 20 }}>
          {!dashboard ? (
            <div className="chart-card"><p className="muted-note">Select or create a dashboard to begin.</p></div>
          ) : (
            <>
              <div className="chart-card">
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', alignItems: 'flex-start' }}>
                  <div>
                    <p className="eyebrow">Dashboard</p>
                    <h2>{dashboard.name}</h2>
                    <p className="muted-note">{dashboard.description || "No description."}</p>
                    <p className="muted-note">Dataset: {dashboard.dataset_filename || "None selected"} {dashboard.updated_at ? `• Updated ${formatTimestamp(dashboard.updated_at)}` : ''}</p>
                  </div>
                  {canWrite && (
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <button className="secondary-button" onClick={onRename} disabled={busy}><Pencil size={15}/> Rename</button>
                      <button className="secondary-button" onClick={()=>loadDashboardData(dashboard.id)} disabled={busy}><RefreshCw size={15}/> Refresh</button>
                      <button className="secondary-button" onClick={onDeleteDashboard} disabled={busy} style={{ color: '#b91c1c' }}><Trash2 size={15}/> Delete</button>
                    </div>
                  )}
                </div>
                {canWrite && (
                  <div style={{ marginTop: 12, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                    <label className="muted-note">Dataset</label>
                    <select className="field-input" style={{ maxWidth: 360 }} value={dashboard.dataset_id || ''} onChange={(e)=>onDatasetChange(e.target.value)}>
                      <option value="">Select dataset</option>
                      {datasets.map((ds) => <option key={ds.id} value={ds.id}>{ds.filename} (#{ds.id})</option>)}
                    </select>
                  </div>
                )}
                {canWrite && (
                  <details style={{ marginTop: 14 }}>
                    <summary style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8 }}><Share2 size={16}/> Sharing ({shares.length})</summary>
                    <form onSubmit={onShareDashboard} style={{ display:'flex', gap:8, flexWrap:'wrap', alignItems:'center', marginTop:10 }}>
                      <input className="field-input" type="email" placeholder="user@example.com" value={shareForm.email} onChange={(e)=>setShareForm({...shareForm,email:e.target.value})} required />
                      <select className="field-input" style={{ maxWidth: 140 }} value={shareForm.permission} onChange={(e)=>setShareForm({...shareForm,permission:e.target.value})}>
                        <option value="view">Can view</option>
                        <option value="edit">Can edit</option>
                      </select>
                      <button className="secondary-button" type="submit" disabled={busy}>Share</button>
                    </form>
                    {shares.length > 0 ? (
                      <ul style={{ listStyle:'none', padding:0, margin:'10px 0 0', display:'grid', gap:6 }}>
                        {shares.map((share) => (
                          <li key={share.id} style={{ display:'flex', alignItems:'center', justifyContent:'space-between', gap:8 }}>
                            <span className="muted-note">{share.shared_with_email} <span style={{ opacity:0.7 }}>({share.permission})</span></span>
                            <button className="secondary-button" onClick={()=>onRevokeShare(share.shared_with_user_id)} disabled={busy}>Revoke</button>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted-note" style={{ marginTop: 10 }}>Not shared with anyone.</p>
                    )}
                  </details>
                )}
              </div>

              <div className="chart-card">
                <h3 style={{ display:'flex', alignItems:'center', gap:8 }}><Filter size={16}/> Filters</h3>
                <div style={{ display:'grid', gridTemplateColumns:'repeat(auto-fit,minmax(180px,1fr))', gap: 10 }}>
                  <label className="field-group"><span className="field-label">Date column</span>
                    <select className="field-input" value={filterDraft.date_column || ''} onChange={(e)=>setFilterDraft({...filterDraft,date_column:e.target.value})}>
                      <option value="">(none)</option>
                      {filterOptions.filter(o=>o.type==='date').map(o=><option key={o.column} value={o.column}>{o.column}</option>)}
                    </select>
                  </label>
                  <label className="field-group"><span className="field-label">Date from</span>
                    <input className="field-input" type="date" value={filterDraft.date_from || ''} onChange={(e)=>setFilterDraft({...filterDraft,date_from:e.target.value})} />
                  </label>
                  <label className="field-group"><span className="field-label">Date to</span>
                    <input className="field-input" type="date" value={filterDraft.date_to || ''} onChange={(e)=>setFilterDraft({...filterDraft,date_to:e.target.value})} />
                  </label>
                  {filterOptions.filter(o=>o.type==='category').slice(0,3).map((opt) => (
                    <label className="field-group" key={opt.column}><span className="field-label">{opt.column}</span>
                      <select className="field-input" multiple value={filterDraft.categories?.[opt.column] || []} onChange={(e)=>{
                        const vals = Array.from(e.target.selectedOptions).map(o=>o.value);
                        setFilterDraft({...filterDraft, categories: {...(filterDraft.categories||{}), [opt.column]: vals}});
                      }} size={Math.min(4, Math.max(3, (opt.values||[]).length))}>
                        {(opt.values||[]).map(v => <option key={v} value={v}>{v}</option>)}
                      </select>
                    </label>
                  ))}
                </div>
                {canWrite && <div style={{ marginTop: 10, display:'flex', gap:8 }}>
                  <button className="upload-button" onClick={applyFilters} disabled={busy}>Apply filters</button>
                  <button className="secondary-button" onClick={clearFilters} disabled={busy}>Clear filters</button>
                </div>}
                <p className="muted-note" style={{marginTop:8}}>Tip: hold Ctrl/Cmd to select multiple category values. Filters are saved to the dashboard.</p>
              </div>

              {canWrite && (
                <div className="chart-card">
                  <h3>{editingChartId ? 'Edit chart' : 'Add chart'}</h3>
                  <form onSubmit={onSubmitChart} style={{ display:'grid', gridTemplateColumns:'repeat(auto-fit,minmax(180px,1fr))', gap: 10 }}>
                    <label className="field-group"><span className="field-label">Dataset</span>
                      <select className="field-input" value={dashboard.dataset_id || ''} onChange={(e)=>onDatasetChange(e.target.value)} disabled={!canWrite || busy}>
                        <option value="">Select dataset</option>
                        {datasets.map((ds) => <option key={ds.id} value={ds.id}>{ds.filename} (#{ds.id})</option>)}
                      </select>
                    </label>
                    <label className="field-group"><span className="field-label">Chart type</span>
                      <select className="field-input" value={chartForm.chart_type} onChange={(e)=>setChartForm({...chartForm,chart_type:e.target.value})}>
                        {CHART_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
                      </select>
                    </label>
                    <label className="field-group"><span className="field-label">Title</span>
                      <input className="field-input" value={chartForm.title} onChange={(e)=>setChartForm({...chartForm,title:e.target.value})} placeholder="Chart title" required />
                    </label>
                    <label className="field-group"><span className="field-label">X-axis / Category</span>
                      <select className="field-input" value={chartForm.x_key} onChange={(e)=>setChartForm({...chartForm,x_key:e.target.value})}>
                        <option value="">(none)</option>
                        {columns.map(c => <option key={c.name} value={c.name}>{c.name} ({c.type})</option>)}
                      </select>
                    </label>
                    <label className="field-group"><span className="field-label">Y-axis / Value</span>
                      <select className="field-input" value={chartForm.y_key} onChange={(e)=>setChartForm({...chartForm,y_key:e.target.value})}>
                        <option value="">(none / count)</option>
                        {columns.map(c => <option key={c.name} value={c.name}>{c.name} ({c.type})</option>)}
                      </select>
                    </label>
                    <label className="field-group"><span className="field-label">Aggregation</span>
                      <select className="field-input" value={chartForm.aggregation} onChange={(e)=>setChartForm({...chartForm,aggregation:e.target.value})}>
                        {AGGS.map(a => <option key={a} value={a}>{a}</option>)}
                      </select>
                    </label>
                    <label className="field-group"><span className="field-label">Width</span>
                      <select className="field-input" value={chartForm.width} onChange={(e)=>setChartForm({...chartForm,width:Number(e.target.value)})}>
                        {[1,2,3,4].map(n=><option key={n} value={n}>{n} col</option>)}
                      </select>
                    </label>
                    <div style={{ display:'flex', gap:8, alignItems:'end' }}>
                      <button className="upload-button" type="submit" disabled={busy || !dashboard.dataset_id}><Save size={15}/> {editingChartId ? 'Update chart' : 'Add chart'}</button>
                      {editingChartId && <button type="button" className="secondary-button" onClick={resetChartForm}><X size={15}/> Cancel</button>}
                    </div>
                  </form>
                  {!dashboard.dataset_id && <p className="muted-note" style={{marginTop:8}}>Select a dataset before adding charts.</p>}
                  {kpiSuggestions.length > 0 && !editingChartId && (
                    <div style={{ marginTop: 12 }}>
                      <p className="muted-note">Quick KPI cards:</p>
                      <div style={{ display:'flex', gap:8, flexWrap:'wrap' }}>
                        {kpiSuggestions.map((k)=> (
                          <button key={k.key} type="button" className="secondary-button" disabled={busy || !dashboard.dataset_id} onClick={()=>addSuggestedKpi(k)}>+ {k.label}</button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              <div>
                <div style={{ display:'flex', justifyContent:'space-between', alignItems:'center', marginBottom: 10 }}>
                  <h3>Charts</h3>
                  <span className="muted-note">{charts.length} chart(s) {dashboardData?.row_count != null ? `• ${dashboardData.row_count} / ${dashboardData.total_rows} rows` : ''}</span>
                </div>
                {charts.length === 0 ? (
                  <div className="chart-card empty-state-card"><p className="muted-note">No charts yet. Add a chart or KPI card above.</p></div>
                ) : (
                  <div style={{ display:'grid', gridTemplateColumns:'repeat(4, minmax(0,1fr))', gap: 16 }}>
                    {charts.map((chart) => (
                      <div key={chart.id} className="chart-card" style={{ gridColumn: `span ${Math.min(4, Math.max(1, chart.width || 1))}`, minWidth: 0 }}>
                        <div style={{ display:'flex', justifyContent:'space-between', gap:8, alignItems:'flex-start', marginBottom: 8 }}>
                          <div>
                            <h3 style={{ marginBottom: 4 }}>{chart.title}</h3>
                            <p className="muted-note" style={{ margin:0, fontSize:12 }}>{chart.chart_type} {chart.y_key ? `• ${chart.aggregation} of ${chart.y_key}` : ''} {chart.x_key ? `by ${chart.x_key}` : ''}</p>
                          </div>
                          {canWrite && (
                            <div style={{ display:'flex', gap:4, flexWrap:'wrap', justifyContent:'flex-end' }}>
                              <button className="secondary-button" title="Move left/up" onClick={()=>moveChart(chart.id,-1)} disabled={busy}>↑</button>
                              <button className="secondary-button" title="Move right/down" onClick={()=>moveChart(chart.id,1)} disabled={busy}>↓</button>
                              <button className="secondary-button" title="Make narrower" onClick={()=>onLayoutChange(chart.id,{width: Math.max(1,(chart.width||1)-1)})} disabled={busy}>-W</button>
                              <button className="secondary-button" title="Make wider" onClick={()=>onLayoutChange(chart.id,{width: Math.min(4,(chart.width||1)+1)})} disabled={busy}>+W</button>
                              <button className="secondary-button" title="Edit" onClick={()=>onEditChart(chart)} disabled={busy}><Pencil size={14}/></button>
                              <button className="secondary-button" title="Remove" onClick={()=>onDeleteChart(chart.id)} disabled={busy} style={{ color:'#b91c1c' }}><Trash2 size={14}/></button>
                            </div>
                          )}
                        </div>
                        <ChartRenderer chart={chart} />
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {dashboard.dataset_id && (
                <DatasetTable
                  key={dashboard.dataset_id}
                  datasetId={dashboard.dataset_id}
                  filters={dashboard.filters}
                />
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
