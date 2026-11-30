import { useMemo, useState } from "react";
import type { DeviceStatus, DeviceType, Item } from "../api/items";
import type { NetworkData } from "../hooks/useNetworkData";
import DeviceTable from "../components/DeviceTable";
import ErrorBanner from "../components/ErrorBanner";
import { PlusIcon, SearchIcon } from "../components/Icons";

export default function ItemsPage({ data, onAddDevice }: { data: NetworkData; onAddDevice: () => void }) {
  const { devices, loading, error } = data;
  const [query, setQuery] = useState("");
  const [type, setType] = useState<DeviceType | "all">("all");
  const [status, setStatus] = useState<DeviceStatus | "all">("all");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return devices.filter(
      (d) =>
        (type === "all" || d.device_type === type) &&
        (status === "all" || d.status === status) &&
        (!q || [d.name, d.device_id, d.ip_address].some((v) => v.toLowerCase().includes(q))),
    );
  }, [devices, query, type, status]);

  const toggle = (d: Item) => data.setDeviceStatus(d.device_id, d.status === "online" ? "offline" : "online");
  const remove = (d: Item) => data.removeDevice(d.device_id);

  return (
    <>
      <div className="page-head">
        <div>
          <p className="eyebrow">Inventory</p>
          <h1>Devices</h1>
          <p className="muted">Register, monitor, and retire network devices.</p>
        </div>
        <button className="btn primary" onClick={onAddDevice}>
          <PlusIcon /> Add device
        </button>
      </div>

      {error && (
        <ErrorBanner title="Could not load devices." message={error} onDismiss={data.dismissError} onRetry={() => void data.refresh()} />
      )}

      <section className="card pad">
        <div className="toolbar">
          <label className="search">
            <SearchIcon size={16} />
            <input placeholder="Search name, ID, or IP" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search devices" />
          </label>
          <select value={type} onChange={(e) => setType(e.target.value as DeviceType | "all")} aria-label="Filter by type">
            <option value="all">All types</option>
            <option value="router">Routers</option>
            <option value="switch">Switches</option>
            <option value="server">Servers</option>
          </select>
          <select value={status} onChange={(e) => setStatus(e.target.value as DeviceStatus | "all")} aria-label="Filter by status">
            <option value="all">Any status</option>
            <option value="online">Online</option>
            <option value="offline">Offline</option>
          </select>
          <span className="muted count">
            {filtered.length} of {devices.length}
          </span>
        </div>

        <DeviceTable
          devices={filtered}
          loading={loading}
          onToggleStatus={toggle}
          onDelete={remove}
          emptyText={devices.length ? "No devices match your filters." : "No devices registered yet. Add your first device to start monitoring."}
        />
      </section>
    </>
  );
}
