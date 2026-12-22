import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import {
  Activity,
  Database,
  Eye,
  FileBarChart,
  FileSpreadsheet,
  FileText,
  RefreshCw,
  Share2,
  Trash2
} from "lucide-react";

import { canWrite as canWriteRole, useAuth } from "../auth/authContext";
import {
  deleteDataset,
  deleteReport,
  downloadReportFile,
  getApiError,
  getDataset,
  listDatasetShares,
  listDatasets,
  listReports,
  listSharedWithMe,
  listWorkspaceActivity,
  listWorkspaces,
  shareDataset,
  shareReport
} from "../api";
import { formatTimestamp, number } from "../format";
import DatasetTable from "../components/DatasetTable";

const TABS = [
  { id: "overview", label: "My Workspace" },
  { id: "datasets", label: "My Datasets" },
  { id: "reports", label: "My Reports" },
  { id: "shared", label: "Shared With Me" },
  { id: "activity", label: "Activity" }
];

const ACTION_LABELS = {
  "dataset.uploaded": "Dataset uploaded",
  "dataset.deleted": "Dataset deleted",
  "dataset.shared": "Dataset shared",
  "dataset.share_revoked": "Dataset share revoked",
  "insights.generated": "Insights generated",
  "report.generated": "Report generated",
  "report.deleted": "Report deleted",
  "report.shared": "Report shared",
  "report.share_revoked": "Report share revoked",
  "history.deleted": "History entry deleted"
};

const ownerLabel = (item, currentUser) => {
  if (item.owner_id && currentUser?.id === item.owner_id) {
    return "You";
  }
  return item.owner_name || item.owner_email || "Unknown owner";
};

function StatCard({ icon, label, value }) {
  return (
    <div className="workspace-stat-card">
      <span className="workspace-stat-icon">{icon}</span>
      <div>
        <p>{label}</p>
        <strong>{value}</strong>
      </div>
    </div>
  );
}

function EmptyState({ children }) {
  return <p className="muted-note workspace-empty">{children}</p>;
}

export default function WorkspacePage() {
  const auth = useAuth();
  const user = auth?.user;
  const params = useParams();

  const canWrite = canWriteRole(user);
  const isAdmin = user?.role === "admin";

  const initialSection = TABS.some((tab) => tab.id === params.section)
    ? params.section
    : "overview";

  const [section, setSection] = useState(initialSection);
  const [workspaces, setWorkspaces] = useState([]);
  const [selectedWorkspace, setSelectedWorkspace] = useState(null);
  const [datasets, setDatasets] = useState([]);
  const [reports, setReports] = useState([]);
  const [shared, setShared] = useState({ datasets: [], reports: [] });
  const [activity, setActivity] = useState([]);
  const [datasetDetail, setDatasetDetail] = useState(null);
  const [shareTarget, setShareTarget] = useState(null);
  const [shareForm, setShareForm] = useState({ email: "", permission: "view" });
  const [reloadKey, setReloadKey] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;

    (async () => {
      await Promise.resolve();
      if (!active) return;

      try {
        const [workspacesResponse, sharedResponse] = await Promise.all([
          listWorkspaces(),
          listSharedWithMe()
        ]);
        if (!active) return;

        const items = workspacesResponse.data?.items || [];
        setWorkspaces(items);
        setShared(sharedResponse.data || { datasets: [], reports: [] });
        setSelectedWorkspace((current) => {
          if (current && items.some((item) => item.id === current.id)) {
            return current;
          }
          return (
            items.find(
              (item) => item.kind === "personal" && item.owner_id === user?.id
            ) ||
            items.find((item) => item.kind === "personal") ||
            items[0] ||
            null
          );
        });
      } catch (err) {
        if (active) {
          setError(getApiError(err, "Unable to load your workspace."));
          setLoading(false);
        }
      }
    })();

    return () => {
      active = false;
    };
  }, [user?.id, reloadKey]);

  useEffect(() => {
    if (!selectedWorkspace?.id) return undefined;

    let active = true;

    (async () => {
      await Promise.resolve();
      if (!active) return;

      setLoading(true);
      setError("");

      try {
        const [datasetsResponse, reportsResponse, activityResponse] =
          await Promise.all([
            listDatasets({ workspace_id: selectedWorkspace.id }),
            listReports({ workspace_id: selectedWorkspace.id }),
            listWorkspaceActivity(selectedWorkspace.id)
          ]);
        if (!active) return;

        setDatasets(datasetsResponse.data?.items || []);
        setReports(reportsResponse.data?.items || []);
        setActivity(activityResponse.data?.items || []);
      } catch (err) {
        if (active) {
          setError(getApiError(err, "Unable to load workspace resources."));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();

    return () => {
      active = false;
    };
  }, [selectedWorkspace?.id, reloadKey]);

  const refresh = () => setReloadKey((value) => value + 1);

  const canManage = (item) =>
    Boolean(user) && (isAdmin || item.owner_id === user.id);

  const sharedCount = useMemo(
    () => (shared.datasets?.length || 0) + (shared.reports?.length || 0),
    [shared]
  );

  const openShare = (type, id) => {
    setError("");
    setNotice("");
    setShareTarget(
      shareTarget?.type === type && shareTarget?.id === id ? null : { type, id }
    );
    setShareForm({ email: "", permission: "view" });
  };

  const handleShare = async (event, type, id) => {
    event.preventDefault();
    const email = shareForm.email.trim();
    if (!email) {
      setError("Enter the email address of the person to share with.");
      return;
    }

    setBusyId(`${type}-${id}`);
    setError("");
    setNotice("");

    try {
      const payload = { email, permission: shareForm.permission };
      if (type === "dataset") {
        await shareDataset(id, payload);
      } else {
        await shareReport(id, payload);
      }
      setNotice(`Shared with ${email}.`);
      setShareTarget(null);
      setShareForm({ email: "", permission: "view" });
      refresh();
    } catch (err) {
      setError(getApiError(err, "Unable to share this resource."));
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (type, id) => {
    setBusyId(`${type}-${id}`);
    setError("");
    setNotice("");

    try {
      if (type === "dataset") {
        await deleteDataset(id);
      } else {
        await deleteReport(id);
      }
      if (datasetDetail?.id === id) setDatasetDetail(null);
      setNotice("Resource deleted.");
      refresh();
    } catch (err) {
      setError(getApiError(err, "Unable to delete this resource."));
    } finally {
      setBusyId(null);
    }
  };

  const handleDownload = async (reportId, format) => {
    setBusyId(`download-${format}-${reportId}`);
    setError("");

    try {
      await downloadReportFile(reportId, format);
    } catch (err) {
      setError(getApiError(err, `Unable to download the ${format} report.`));
    } finally {
      setBusyId(null);
    }
  };

  const handleViewDataset = async (dataset) => {
    if (datasetDetail?.id === dataset.id) {
      setDatasetDetail(null);
      return;
    }

    setBusyId(`view-${dataset.id}`);
    setError("");

    try {
      const response = await getDataset(dataset.id);
      const sharesResponse = await listDatasetShares(dataset.id).catch(() => ({
        data: { items: [] }
      }));
      setDatasetDetail({
        ...response.data,
        shares: sharesResponse.data?.items || []
      });
    } catch (err) {
      setError(getApiError(err, "Unable to load this dataset."));
    } finally {
      setBusyId(null);
    }
  };

  const renderShareForm = (type, item) => {
    if (shareTarget?.type !== type || shareTarget?.id !== item.id) return null;

    return (
      <form
        className="workspace-share-form"
        onSubmit={(event) => handleShare(event, type, item.id)}
      >
        <input
          type="email"
          aria-label={`Share ${item.filename} with email`}
          placeholder="person@example.com"
          value={shareForm.email}
          onChange={(event) =>
            setShareForm((current) => ({
              ...current,
              email: event.target.value
            }))
          }
        />
        <select
          aria-label={`Permission for ${item.filename}`}
          value={shareForm.permission}
          onChange={(event) =>
            setShareForm((current) => ({
              ...current,
              permission: event.target.value
            }))
          }
        >
          <option value="view">Can view</option>
          <option value="edit">Can edit</option>
        </select>
        <button className="upload-button" type="submit" disabled={busyId !== null}>
          Share
        </button>
      </form>
    );
  };

  const renderOverview = () => (
    <section className="workspace-section" aria-label="Workspace overview">
      <div className="workspace-panel">
        <h3>Workspace details</h3>
        <dl className="workspace-details">
          <div>
            <dt>Workspace</dt>
            <dd>{selectedWorkspace?.name || "Personal workspace"}</dd>
          </div>
          <div>
            <dt>Type</dt>
            <dd>{selectedWorkspace?.kind || "personal"}</dd>
          </div>
          <div>
            <dt>Owner</dt>
            <dd>
              {selectedWorkspace
                ? selectedWorkspace.owner_name ||
                  selectedWorkspace.owner_email ||
                  user?.full_name ||
                  user?.email
                : user?.email || "—"}
            </dd>
          </div>
          <div>
            <dt>Created</dt>
            <dd>{formatTimestamp(selectedWorkspace?.created_at)}</dd>
          </div>
        </dl>
      </div>

      <div className="workspace-panel">
        <h3>Quick actions</h3>
        <div className="workspace-quick-actions">
          <button className="secondary-button" onClick={() => setSection("datasets")}>
            <Database size={16} /> View my datasets
          </button>
          <button className="secondary-button" onClick={() => setSection("reports")}>
            <FileBarChart size={16} /> View my reports
          </button>
          <button className="secondary-button" onClick={() => setSection("shared")}>
            <Share2 size={16} /> Shared with me
          </button>
          <button className="secondary-button" onClick={() => setSection("activity")}>
            <Activity size={16} /> Activity history
          </button>
        </div>
      </div>

      {workspaces.length > 1 && (
        <div className="workspace-panel">
          <h3>Accessible workspaces</h3>
          <ul className="workspace-list">
            {workspaces.map((workspace) => (
              <li key={workspace.id}>
                <strong>{workspace.name}</strong>
                <span className="muted-note">
                  {workspace.kind} ·{" "}
                  {workspace.owner_email || workspace.owner_name || "owner"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );

  const renderDatasets = () => (
    <section className="workspace-section" aria-label="My datasets">
      {datasets.length === 0 && !loading ? (
        <EmptyState>
          No datasets yet. Analysts and admins can upload a dataset from the
          dashboard.
        </EmptyState>
      ) : (
        <div className="table-wrapper">
          <table className="preview-table workspace-table">
            <thead>
              <tr>
                <th>Dataset</th>
                <th>Owner</th>
                <th>Uploaded</th>
                <th>Records</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {datasets.map((dataset) => (
                <tr key={dataset.id}>
                  <td>
                    {dataset.filename}
                    {renderShareForm("dataset", dataset)}
                    {datasetDetail?.id === dataset.id && (
                      <div className="workspace-dataset-detail">
                        <p className="muted-note">
                          Records:{" "}
                          {number(
                            datasetDetail.payload?.analysis?.summary?.total_records ??
                              dataset.record_count
                          )}{" "}
                          · Columns:{" "}
                          {number(
                            datasetDetail.payload?.analysis?.summary?.total_columns
                          )}
                        </p>
                        {datasetDetail.shares?.length > 0 && (
                          <p className="muted-note">
                            Shared with {datasetDetail.shares.length} user(s).
                          </p>
                        )}
                      </div>
                    )}
                  </td>
                  <td>{ownerLabel(dataset, user)}</td>
                  <td>{formatTimestamp(dataset.created_at)}</td>
                  <td>{dataset.record_count ?? "—"}</td>
                  <td>
                    {dataset.shared ? (
                      <span className="workspace-share-badge">
                        {dataset.permission || "view"}
                      </span>
                    ) : (
                      <span className="workspace-owner-badge">Private</span>
                    )}
                  </td>
                  <td>
                    <div className="history-actions">
                      <button
                        className="icon-button"
                        title="View dataset"
                        onClick={() => handleViewDataset(dataset)}
                        disabled={busyId !== null}
                      >
                        <Eye size={16} />
                      </button>
                      {canWrite && canManage(dataset) && (
                        <button
                          className="icon-button"
                          title="Share dataset"
                          onClick={() => openShare("dataset", dataset.id)}
                          disabled={busyId !== null}
                        >
                          <Share2 size={16} />
                        </button>
                      )}
                      {canWrite && canManage(dataset) && (
                        <button
                          className="icon-button danger"
                          title="Delete dataset"
                          onClick={() => handleDelete("dataset", dataset.id)}
                          disabled={busyId !== null}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {datasetDetail?.id && (
        <DatasetTable
          key={datasetDetail.id}
          datasetId={datasetDetail.id}
          title={`Dataset Table: ${datasetDetail.filename || ""}`}
        />
      )}
    </section>
  );

  const renderReports = () => (
    <section className="workspace-section" aria-label="My reports">
      {reports.length === 0 && !loading ? (
        <EmptyState>
          No reports yet. Generate a report from the dashboard after uploading a
          dataset.
        </EmptyState>
      ) : (
        <div className="table-wrapper">
          <table className="preview-table workspace-table">
            <thead>
              <tr>
                <th>Report</th>
                <th>Owner</th>
                <th>Generated</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {reports.map((report) => (
                <tr key={report.id}>
                  <td>
                    Report #{report.id}
                    <span className="muted-note workspace-subtle">
                      {report.filename}
                    </span>
                    {renderShareForm("report", report)}
                  </td>
                  <td>{ownerLabel(report, user)}</td>
                  <td>{formatTimestamp(report.created_at)}</td>
                  <td>
                    {report.shared ? (
                      <span className="workspace-share-badge">
                        {report.permission || "view"}
                      </span>
                    ) : (
                      <span className="workspace-owner-badge">Private</span>
                    )}
                  </td>
                  <td>
                    <div className="history-actions">
                      <button
                        className="icon-button"
                        title="Download PDF"
                        onClick={() => handleDownload(report.id, "pdf")}
                        disabled={busyId !== null}
                      >
                        <FileText size={16} />
                      </button>
                      <button
                        className="icon-button"
                        title="Download Excel"
                        onClick={() => handleDownload(report.id, "excel")}
                        disabled={busyId !== null}
                      >
                        <FileSpreadsheet size={16} />
                      </button>
                      {canWrite && canManage(report) && (
                        <button
                          className="icon-button"
                          title="Share report"
                          onClick={() => openShare("report", report.id)}
                          disabled={busyId !== null}
                        >
                          <Share2 size={16} />
                        </button>
                      )}
                      {canWrite && canManage(report) && (
                        <button
                          className="icon-button danger"
                          title="Delete report"
                          onClick={() => handleDelete("report", report.id)}
                          disabled={busyId !== null}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );

  const renderShared = () => {
    const sharedDatasets = shared.datasets || [];
    const sharedReports = shared.reports || [];
    const isEmpty = sharedDatasets.length === 0 && sharedReports.length === 0;

    return (
      <section className="workspace-section" aria-label="Shared with me">
        {isEmpty ? (
          <EmptyState>
            Nothing has been shared with you yet. Resources shared by teammates
            will appear here.
          </EmptyState>
        ) : (
          <div className="workspace-shared-grid">
            {sharedDatasets.map((dataset) => (
              <article className="workspace-shared-card" key={`d-${dataset.id}`}>
                <span className="workspace-resource-type">
                  <Database size={16} /> Dataset
                </span>
                <h3>{dataset.filename}</h3>
                <p className="muted-note">
                  Shared by {dataset.owner_name || dataset.owner_email || "owner"}
                </p>
                <div className="workspace-shared-meta">
                  <span className="workspace-share-badge">
                    {dataset.permission || "view"}
                  </span>
                  <span className="muted-note">
                    {dataset.record_count ?? "—"} records
                  </span>
                </div>
                <button
                  className="secondary-button"
                  onClick={() => handleViewDataset(dataset)}
                >
                  <Eye size={16} /> View details
                </button>
              </article>
            ))}

            {sharedReports.map((report) => (
              <article className="workspace-shared-card" key={`r-${report.id}`}>
                <span className="workspace-resource-type">
                  <FileBarChart size={16} /> Report
                </span>
                <h3>Report #{report.id}</h3>
                <p className="muted-note">
                  {report.filename} · shared by{" "}
                  {report.owner_name || report.owner_email || "owner"}
                </p>
                <div className="workspace-shared-meta">
                  <span className="workspace-share-badge">
                    {report.permission || "view"}
                  </span>
                  <span className="muted-note">
                    {formatTimestamp(report.shared_at)}
                  </span>
                </div>
                <div className="history-actions">
                  <button
                    className="icon-button"
                    title="Download PDF"
                    onClick={() => handleDownload(report.id, "pdf")}
                    disabled={busyId !== null}
                  >
                    <FileText size={16} />
                  </button>
                  <button
                    className="icon-button"
                    title="Download Excel"
                    onClick={() => handleDownload(report.id, "excel")}
                    disabled={busyId !== null}
                  >
                    <FileSpreadsheet size={16} />
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    );
  };

  const renderActivity = () => (
    <section className="workspace-section" aria-label="Activity history">
      {activity.length === 0 && !loading ? (
        <EmptyState>No activity has been recorded yet.</EmptyState>
      ) : (
        <ol className="workspace-activity-list">
          {activity.map((entry) => (
            <li key={entry.id}>
              <span className="workspace-activity-dot" />
              <div>
                <p>
                  <strong>
                    {ACTION_LABELS[entry.action] || entry.action}
                  </strong>{" "}
                  {entry.resource_type ? `· ${entry.resource_type}` : ""}
                  {entry.resource_id ? ` #${entry.resource_id}` : ""}
                </p>
                <p className="muted-note">
                  {entry.actor_name || entry.actor_email || "Unknown user"} ·{" "}
                  {formatTimestamp(entry.created_at)}
                </p>
                {entry.metadata?.filename && (
                  <p className="muted-note">{entry.metadata.filename}</p>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );

  return (
    <div className="workspace-page">
      <header className="workspace-header">
        <div>
          <h1>My Workspace</h1>
          <p className="muted-note">
            A private space for your datasets and reports, plus everything
            teammates have shared with you.
          </p>
        </div>
        <a className="secondary-button workspace-back" href="/">
          Back to dashboard
        </a>
      </header>

      <section className="workspace-user-card" aria-label="Workspace user information">
        <div className="workspace-avatar">
          {(user?.full_name || user?.email || "U").charAt(0).toUpperCase()}
        </div>
        <div className="workspace-user-info">
          <h2>{user?.full_name || user?.email || "Unknown user"}</h2>
          <p className="muted-note">{user?.email}</p>
          <div className="workspace-meta">
            <span className="role-badge">{user?.role}</span>
            <span>{selectedWorkspace?.name || "Personal workspace"}</span>
            {user?.created_at && (
              <span>
                Member since {new Date(user.created_at).toLocaleDateString()}
              </span>
            )}
          </div>
        </div>
        {workspaces.length > 1 && (
          <label className="workspace-selector">
            <span>Workspace</span>
            <select
              aria-label="Workspace"
              value={selectedWorkspace?.id || ""}
              onChange={(event) => {
                const next = workspaces.find(
                  (workspace) => workspace.id === Number(event.target.value)
                );
                setSelectedWorkspace(next || null);
                setDatasetDetail(null);
              }}
            >
              {workspaces.map((workspace) => (
                <option key={workspace.id} value={workspace.id}>
                  {workspace.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </section>

      <div className="workspace-stats">
        <StatCard icon={<Database size={20} />} label="Datasets" value={datasets.length} />
        <StatCard
          icon={<FileBarChart size={20} />}
          label="Reports"
          value={reports.length}
        />
        <StatCard icon={<Share2 size={20} />} label="Shared with me" value={sharedCount} />
        <StatCard icon={<Activity size={20} />} label="Activity" value={activity.length} />
      </div>

      <nav className="workspace-tabs" aria-label="Workspace sections">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            className={section === tab.id ? "active" : ""}
            aria-pressed={section === tab.id}
            onClick={() => setSection(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </nav>

      <div className="workspace-toolbar">
        <button
          className="secondary-button"
          onClick={refresh}
          disabled={loading}
        >
          <RefreshCw size={16} />
          {loading ? "Loading..." : "Refresh"}
        </button>
      </div>

      {error && (
        <div className="error-message" role="alert">
          {error}
        </div>
      )}
      {notice && <div className="success-message">{notice}</div>}

      {section === "overview" && renderOverview()}
      {section === "datasets" && renderDatasets()}
      {section === "reports" && renderReports()}
      {section === "shared" && renderShared()}
      {section === "activity" && renderActivity()}
    </div>
  );
}
