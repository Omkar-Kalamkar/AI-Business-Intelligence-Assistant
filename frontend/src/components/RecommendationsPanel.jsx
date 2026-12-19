import { Lightbulb } from "lucide-react";

import { formatEvidence } from "../format";

const PRIORITY_LABELS = {
  high: "High priority",
  medium: "Medium priority",
  low: "Low priority"
};

export default function RecommendationsPanel({ recommendations }) {
  if (!recommendations || recommendations.length === 0) return null;

  return (
    <div className="chart-card insight-panel">
      <h3>
        <Lightbulb size={18} /> AI Business Recommendations
      </h3>

      <p className="muted-note">
        Generated from verified analysis results. Every recommendation
        includes its reason and supporting figures.
      </p>

      <div className="recommendation-cards">
        {recommendations.map((item, index) => {
          const evidence = Array.isArray(item.evidence)
            ? item.evidence
            : Array.isArray(item.supporting_data)
              ? item.supporting_data
              : [];

          return (
            <div
              key={item.id || index}
              className={`recommendation-card priority-${item.priority}`}
            >
              <div className="recommendation-header">
                <h4>{item.title}</h4>
                <span className={`priority-badge priority-${item.priority}`}>
                  {PRIORITY_LABELS[item.priority] || item.priority}
                </span>
              </div>

              <p>
                <strong>Suggested action:</strong>{" "}
                {item.suggested_action || item.recommendation}
              </p>

              <p className="recommendation-reason">
                <strong>Observation:</strong> {item.observation || item.reason}
              </p>

              {item.expected_impact && (
                <p className="recommendation-reason">
                  <strong>Expected impact (estimate):</strong>{" "}
                  {item.expected_impact}
                </p>
              )}

              {evidence.length > 0 && (
                <div className="evidence-chips">
                  {evidence.map((evidenceItem) => (
                    <span
                      key={evidenceItem.label}
                      className="evidence-chip"
                    >
                      {evidenceItem.label}:{" "}
                      <strong>{formatEvidence(evidenceItem)}</strong>
                    </span>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
