import type { NetworkData } from "../hooks/useNetworkData";
import AlertList from "../components/AlertList";
import DeviceTable from "../components/DeviceTable";
import ErrorBanner from "../components/ErrorBanner";
import { ArrowUpRightIcon, PlusIcon } from "../components/Icons";
import NetworkPulse from "../components/NetworkPulse";
import StatCards from "../components/StatCards";

const PREVIEW_ROWS = 5;

export default function OverviewPage({ data, onAddDevice }: { data: NetworkData; onAddDevice: () => void }) {
  const { devices, alerts, loading, error } = data;
  const toggle = (d: (typeof devices)[number]) =>
    data.setDeviceStatus(d.device_id, d.status === "online" ? "offline" : "online");

  return (
    <>
      <div className="page-head">
        <div>
          <p className="eyebrow">Network monitoring</p>
          <h1>Network overview</h1>
          <p className="muted">Live status across your managed network.</p>
        </div>
        <button className="btn primary" onClick={onAddDevice}>
          <PlusIcon /> Add device
        </button>
      </div>

      {error && (
        <ErrorBanner title="Could not load network data." message={error} onDismiss={data.dismissError} onRetry={() => void data.refresh()} />
      )}

      <StatCards devices={devices} alertCount={alerts.length} loading={loading} />

      <div className="grid-2">
        <section className="card pad">
          <div className="card-head">
            <div>
              <p className="eyebrow">Inventory</p>
              <h2>Devices</h2>
            </div>
            <a className="link" href="#/devices">
              View all <ArrowUpRightIcon size={14} />
            </a>
          </div>
          <DeviceTable devices={devices.slice(0, PREVIEW_ROWS)} loading={loading} onToggleStatus={toggle} />
        </section>

        <div className="stack">
          <NetworkPulse devices={devices} loading={loading} />
          <section className="card pad">
            <div className="card-head">
              <div>
                <p className="eyebrow">Activity</p>
                <h2>Recent alerts</h2>
              </div>
              <a className="link" href="#/alerts">
                View all <ArrowUpRightIcon size={14} />
              </a>
            </div>
            <AlertList alerts={alerts} loading={loading} limit={4} />
          </section>
        </div>
      </div>
    </>
  );
}
