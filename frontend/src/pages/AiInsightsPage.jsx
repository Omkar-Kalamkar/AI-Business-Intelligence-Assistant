import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, BrainCircuit, RefreshCw } from "lucide-react";

import { api, downloadReport, getApiError } from "../api";
import { canWrite as canWriteRole, useAuth } from "../auth/authContext";
import BusinessInsights from "../components/BusinessInsights";

export default function AiInsightsPage() {
  const auth = useAuth();
  const canWriteAction = auth?.user ? canWriteRole(auth.user) : false;

  const [insights, setInsights] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reportLoading, setReportLoading] = useState(false);

  const fetchInsights = useCallback(async () => {
    try {
      const path = canWriteAction ? "/insights" : "/insights?save=false";
      const response = await api.get(path);
      setInsights(response.data);
    } catch (err) {
      setError(getApiError(err, "Unable to generate AI insights."));
    } finally {
      setLoading(false);
    }
  }, [canWriteAction]);

  useEffect(() => {
    const loadInsights = () => {
      fetchInsights();
    };

    queueMicrotask(loadInsights);
  }, [fetchInsights]);

  const handleRefresh = async () => {
    setLoading(true);
    setError("");
    await fetchInsights();
  };

  const handleDownloadReport = async () => {
    setError("");
    setReportLoading(true);

    try {
      await downloadReport(insights?.insight_id);
    } catch (err) {
      setError(getApiError(err, "Unable to generate PDF report."));
    } finally {
      setReportLoading(false);
    }
  };

  return (
    <main className="main-content">
      <header className="navbar">
        <div className="navbar-title">
          <p className="eyebrow">InsightAI Platform</p>
          <h1>AI Insights</h1>
          <p className="navbar-subtitle">
            Review forecasts, correlations, root-cause drivers and
            data-grounded recommendations in one place.
          </p>
        </div>

        <div className="navbar-actions">
          <button
            type="button"
            className="upload-button secondary-button"
            onClick={handleRefresh}
            disabled={loading}
          >
            <RefreshCw size={18} />
            {loading ? "Refreshing..." : "Refresh Insights"}
          </button>

          <Link className="upload-button" to="/">
            <BrainCircuit size={18} />
            Open Dashboard
          </Link>
        </div>
      </header>

      {error && (
        <div className="status-banner status-banner-error" role="alert">
          <AlertCircle size={18} />
          <span>{error}</span>
        </div>
      )}

      {loading && !insights && (
        <div className="status-banner status-banner-info" role="status">
          <span className="spinner" aria-hidden="true" />
          <span>Generating AI insights...</span>
        </div>
      )}

      {!loading && !insights && !error && (
        <div className="chart-card">
          <p className="muted-note">
            No AI insights are available yet. Upload a dataset from the
            dashboard first.
          </p>
        </div>
      )}

      <BusinessInsights
        insights={insights}
        onRefresh={fetchInsights}
        refreshing={loading}
        showRefresh={false}
        onDownloadReport={handleDownloadReport}
        reportLoading={reportLoading}
      />
    </main>
  );
}
