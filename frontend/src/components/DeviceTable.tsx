import { useState } from "react";
import type { DeviceType, Item } from "../api/items";
import { PowerIcon, RouterIcon, ServerIcon, SwitchIcon, TrashIcon } from "./Icons";

const TYPE_ICON: Record<DeviceType, typeof RouterIcon> = {
  router: RouterIcon,
  switch: SwitchIcon,
  server: ServerIcon,
};

interface DeviceTableProps {
  devices: Item[];
  loading: boolean;
  onToggleStatus: (device: Item) => Promise<void>;
  onDelete?: (device: Item) => Promise<void>;
  emptyText?: string;
}

export default function DeviceTable({ devices, loading, onToggleStatus, onDelete, emptyText }: DeviceTableProps) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(device: Item, action: (d: Item) => Promise<void>, verb: string) {
    setBusyId(device.device_id);
    setError(null);
    try {
      await action(device);
    } catch (err) {
      setError(`Could not ${verb} ${device.device_id}: ${err instanceof Error ? err.message : "request failed"}`);
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(device: Item) {
    if (!onDelete) return;
    if (!window.confirm(`Delete device ${device.name} (${device.device_id})?`)) return;
    await run(device, onDelete, "delete");
  }

  if (loading) {
    return (
      <div className="table-skeleton">
        {[0, 1, 2].map((i) => (
          <span key={i} className="skeleton row" />
        ))}
      </div>
    );
  }

  if (devices.length === 0) {
    return <p className="empty">{emptyText ?? "No devices registered yet."}</p>;
  }

  return (
    <>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Device</th>
              <th>Type</th>
              <th>Address</th>
              <th>Status</th>
              <th aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {devices.map((device) => {
              const Icon = TYPE_ICON[device.device_type];
              const busy = busyId === device.device_id;
              const next = device.status === "online" ? "offline" : "online";
              return (
                <tr key={device.device_id} className={busy ? "busy" : undefined}>
                  <td>
                    <div className="device-cell">
                      <span className="device-icon">
                        <Icon />
                      </span>
                      <span>
                        <span className="device-name">{device.name}</span>
                        <span className="device-id">{device.device_id}</span>
                      </span>
                    </div>
                  </td>
                  <td className="cap">{device.device_type}</td>
                  <td className="mono">{device.ip_address}</td>
                  <td>
                    <span className={`pill ${device.status}`}>
                      <span className="dot" />
                      {device.status === "online" ? "Online" : "Offline"}
                    </span>
                  </td>
                  <td className="actions">
                    <button
                      className={`icon-btn plain ${device.status}`}
                      onClick={() => void run(device, onToggleStatus, `mark ${next}`)}
                      disabled={busy}
                      title={`Mark ${next}`}
                      aria-label={`Mark ${device.device_id} ${next}`}
                    >
                      <PowerIcon />
                    </button>
                    {onDelete && (
                      <button
                        className="icon-btn plain danger"
                        onClick={() => void handleDelete(device)}
                        disabled={busy}
                        title="Delete device"
                        aria-label={`Delete ${device.device_id}`}
                      >
                        <TrashIcon />
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
