import type { Alert } from "../api/alerts";
import { BellIcon } from "./Icons";

function formatTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

function relative(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(diff)) return "";
  const mins = Math.round(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

interface AlertListProps {
  alerts: Alert[];
  loading: boolean;
  limit?: number;
}

export default function AlertList({ alerts, loading, limit }: AlertListProps) {
  if (loading) {
    return (
      <div className="table-skeleton">
        {[0, 1].map((i) => (
          <span key={i} className="skeleton row" />
        ))}
      </div>
    );
  }
  if (alerts.length === 0) {
    return <p className="empty">No alerts recorded. Alerts appear when a device goes offline.</p>;
  }

  const newestFirst = [...alerts].sort((a, b) => b.timestamp.localeCompare(a.timestamp));
  const shown = limit ? newestFirst.slice(0, limit) : newestFirst;

  return (
    <ul className="alert-list">
      {shown.map((alert, i) => (
        <li key={`${alert.device_id}-${alert.timestamp}-${i}`}>
          <span className="alert-icon">
            <BellIcon size={16} />
          </span>
          <div className="alert-body">
            <p>{alert.message}</p>
            <span className="muted" title={formatTime(alert.timestamp)}>
              <span className="mono">{alert.device_id}</span> · {relative(alert.timestamp)}
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}
