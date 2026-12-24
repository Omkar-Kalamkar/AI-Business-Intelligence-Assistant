import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Bell, CheckCheck, RefreshCw, Trash2 } from "lucide-react";
import {
  clearReadNotifications,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from "../api";
import { useAuth } from "../auth/authContext";
import "../styles/Workspace.css";

export default function NotificationsPage() {
  const { token } = useAuth();
  const [items, setItems] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError("");
    try {
      const res = await listNotifications(token, { limit: 100 });
      setItems(Array.isArray(res?.items) ? res.items : []);
      setUnreadCount(Number(res?.unread_count || 0));
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to load notifications.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { queueMicrotask(load); }, [load]);

  const toggleRead = async (n) => {
    try {
      await markNotificationRead(token, n.id, !n.is_read);
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to update notification.");
    }
  };

  const onMarkAll = async () => {
    setError(""); setMessage("");
    try {
      const res = await markAllNotificationsRead(token);
      setMessage(`Marked ${res?.updated || 0} notification(s) as read.`);
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to mark all as read.");
    }
  };

  const onClearRead = async () => {
    setError(""); setMessage("");
    try {
      const res = await clearReadNotifications(token);
      setMessage(`Cleared ${res?.deleted || 0} read notification(s).`);
      await load();
    } catch (err) {
      setError(err?.response?.data?.detail || err?.message || "Failed to clear notifications.");
    }
  };

  return (
    <main className="workspace-page">
      <header className="workspace-header">
        <div>
          <p className="eyebrow">Automation</p>
          <h1><Bell size={22} style={{ verticalAlign: "middle" }} /> Notifications</h1>
          <p className="muted">In-app alerts for KPI rule triggers and scheduled report activity.</p>
        </div>
        <div className="workspace-header-actions">
          <Link className="secondary-btn" to="/">Dashboard</Link>
          <Link className="secondary-btn" to="/schedules">Scheduled Reports</Link>
        </div>
      </header>

      {error && <div className="workspace-alert error">{error}</div>}
      {message && <div className="workspace-alert success">{message}</div>}

      <section className="workspace-card">
        <div className="workspace-card-header">
          <h2>Notification Center ({unreadCount} unread)</h2>
          <div className="workspace-inline-actions">
            <button className="secondary-btn" type="button" onClick={load} disabled={loading}><RefreshCw size={14} /> Refresh</button>
            <button className="secondary-btn" type="button" onClick={onMarkAll} disabled={loading}><CheckCheck size={14} /> Mark all read</button>
            <button className="secondary-btn" type="button" onClick={onClearRead} disabled={loading}><Trash2 size={14} /> Clear read</button>
          </div>
        </div>

        {loading ? <p className="muted">Loading notifications...</p> : null}
        {!loading && items.length === 0 ? <p className="muted">No notifications yet.</p> : null}

        <div className="workspace-list">
          {items.map((n) => (
            <article key={n.id} className="workspace-list-item" style={{ opacity: n.is_read ? 0.75 : 1 }}>
              <div>
                <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  <strong>{n.title}</strong>
                  <span className="workspace-badge">{n.type}</span>
                  <span className="workspace-badge">{n.severity || "info"}</span>
                  {!n.is_read && <span className="workspace-badge">unread</span>}
                </div>
                <p style={{ margin: "6px 0" }}>{n.message}</p>
                <p className="muted small">{n.created_at ? new Date(n.created_at).toLocaleString() : ""}</p>
              </div>
              <div className="workspace-inline-actions">
                <button className="secondary-btn" type="button" onClick={() => toggleRead(n)}>
                  {n.is_read ? "Mark unread" : "Mark read"}
                </button>
              </div>
            </article>
          ))}
        </div>
      </section>
    </main>
  );
}
