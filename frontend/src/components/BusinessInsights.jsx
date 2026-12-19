import { Download, RefreshCw } from "lucide-react";

import AlertsPanel from "./AlertsPanel";
import AnomalyPanel from "./AnomalyPanel";
import TrendChart from "./TrendChart";
import RootCausePanel from "./RootCausePanel";
import RecommendationsPanel from "./RecommendationsPanel";
import ForecastPanel from "./ForecastPanel";
import { formatTimestamp } from "../format";

export default function BusinessInsights({
  insights,
  onRefresh,
  refreshing = false,
  showRefresh = true,
  onDownloadReport,
  reportLoading = false
}) {
  if (!insights) return null;

  return (
    <section className="business-insights" id="business-insights">
      <div className="section-header">
        <h2>Business Insights</h2>

        <div className="section-header-actions">
          {insights.generated_at && (
            <span className="muted-note">
              Generated {formatTimestamp(insights.generated_at)}
            </span>
          )}

          {onDownloadReport && (
            <button
              className="upload-button secondary-button"
              onClick={onDownloadReport}
              disabled={reportLoading}
            >
              <Download size={16} />
              {reportLoading ? "Preparing PDF..." : "Download PDF Report"}
            </button>
          )}

          {showRefresh && onRefresh && (
            <button
              className="upload-button secondary-button"
              onClick={onRefresh}
              disabled={refreshing}
            >
              <RefreshCw size={16} />
              {refreshing ? "Refreshing..." : "Refresh Insights"}
            </button>
          )}
        </div>
      </div>

      {(insights.executive_summary_text || (insights.key_findings||[]).length>0) && (
        <div className="chart-card insight-panel">
          <h3>Executive Summary</h3>
          {insights.executive_summary_text && <p className="muted-note">{insights.executive_summary_text}</p>}
          {(insights.key_findings||[]).length>0 && (
            <ul className="snapshot-insights">
              {insights.key_findings.slice(0,6).map((f,i)=>(<li key={i}><strong>{f.title}:</strong> {f.detail}</li>))}
            </ul>
          )}
          {insights.correlations?.available && (insights.correlations.items||[]).length>0 && (
            <p className="muted-note"><strong>Correlations (not causation):</strong> {(insights.correlations.items||[]).map(c=>`${c.column_a} vs ${c.column_b} (r=${c.coefficient})`).join("; ")}</p>
          )}
        </div>
      )}

      <AlertsPanel alerts={insights.kpi_alerts} />

      <div className="insights-grid">
        <AnomalyPanel anomalies={insights.anomalies} />
        <TrendChart trends={insights.trends} />
      </div>

      <RootCausePanel rootCause={insights.root_cause} />

      <ForecastPanel forecast={insights.forecast} />

      <RecommendationsPanel
        recommendations={insights.recommendations}
      />
    </section>
  );
}
