import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend } from "recharts";
import { TrendingUp } from "lucide-react";
import { number } from "../format";

export default function ForecastPanel({ forecast }) {
  if (!forecast) return null;
  if (!forecast.available) {
    return (
      <div className="chart-card insight-panel">
        <h3><TrendingUp size={18} /> Forecasting</h3>
        <p className="muted-note">{forecast.message || "Forecasting is not available for this dataset."}</p>
      </div>
    );
  }

  const primary = (forecast.forecasts || [])[0];
  const series = primary?.series || [];
  return (
    <div className="chart-card insight-panel">
      <h3><TrendingUp size={18} /> Forecasting (Estimate)</h3>
      <p className="muted-note">{forecast.message}</p>
      {primary && (
        <div className="period-summary">
          <div><p className="muted-note">Next period</p><strong>{primary.next_period}</strong></div>
          <div><p className="muted-note">Predicted</p><strong>{number(primary.next_predicted)}</strong></div>
          <div><p className="muted-note">Confidence</p><strong style={{textTransform:"capitalize"}}>{primary.confidence}</strong></div>
        </div>
      )}
      {series.length > 0 && (
        <ResponsiveContainer width="100%" height={280}>
          <LineChart data={series}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis dataKey="period" minTickGap={24} />
            <YAxis />
            <Tooltip />
            <Legend />
            <Line type="monotone" dataKey="actual" stroke="#6366f1" dot={{r:2}} name="Actual" connectNulls={false} />
            <Line type="monotone" dataKey="predicted" stroke="#f59e0b" strokeDasharray="6 4" dot={{r:3}} name="Predicted (estimate)" connectNulls={false} />
          </LineChart>
        </ResponsiveContainer>
      )}
      {primary?.validation && (
        <p className="muted-note">
          Validation: {primary.validation.method}, holdout {primary.validation.holdout_periods} period(s)
          {primary.validation.mape != null ? `, MAPE ${primary.validation.mape}%` : ""}. Forecasts are estimates, not guarantees.
        </p>
      )}
    </div>
  );
}
