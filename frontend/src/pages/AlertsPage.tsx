import type { NetworkData } from "../hooks/useNetworkData";
import AlertList from "../components/AlertList";
import ErrorBanner from "../components/ErrorBanner";

export default function AlertsPage({ data }: { data: NetworkData }) {
  const { alerts, loading, error } = data;

  return (
    <>
      <div className="page-head">
        <div>
          <p className="eyebrow">Activity</p>
          <h1>Alerts</h1>
          <p className="muted">Recorded whenever a device transitions from online to offline.</p>
        </div>
      </div>

      {error && (
        <ErrorBanner title="Could not load alerts." message={error} onDismiss={data.dismissError} onRetry={() => void data.refresh()} />
      )}

      <section className="card pad">
        <div className="card-head">
          <h2>All alerts</h2>
          <span className="muted">{loading ? "" : `${alerts.length} total`}</span>
        </div>
        <AlertList alerts={alerts} loading={loading} />
      </section>
    </>
  );
}
