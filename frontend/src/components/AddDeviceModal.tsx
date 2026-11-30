import { useEffect, useState, type FormEvent } from "react";
import type { DeviceStatus, DeviceType, ItemCreate } from "../api/items";
import { CloseIcon } from "./Icons";

const EMPTY: ItemCreate = { device_id: "", name: "", device_type: "router", ip_address: "", status: "online" };

interface AddDeviceModalProps {
  onClose: () => void;
  onSubmit: (payload: ItemCreate) => Promise<unknown>;
}

export default function AddDeviceModal({ onClose, onSubmit }: AddDeviceModalProps) {
  const [form, setForm] = useState<ItemCreate>(EMPTY);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    const payload: ItemCreate = { ...form, device_id: form.device_id?.trim() };
    if (!payload.device_id) delete payload.device_id;
    try {
      await onSubmit(payload);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create device");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="add-device-title">
        <div className="modal-head">
          <div>
            <p className="eyebrow">Inventory</p>
            <h2 id="add-device-title">Add device</h2>
          </div>
          <button className="icon-btn plain" onClick={onClose} aria-label="Close">
            <CloseIcon />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="form">
          <label>
            Name
            <input
              required
              maxLength={100}
              autoFocus
              placeholder="Core router"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <label>
            <span>
              Device ID <span className="muted">(optional)</span>
            </span>
            <input
              maxLength={50}
              pattern="[A-Za-z0-9_\-]+"
              title="Letters, numbers, hyphens and underscores only"
              placeholder="RTR-101 — generated if empty"
              value={form.device_id}
              onChange={(e) => setForm({ ...form, device_id: e.target.value })}
            />
          </label>
          <div className="form-row">
            <label>
              Type
              <select value={form.device_type} onChange={(e) => setForm({ ...form, device_type: e.target.value as DeviceType })}>
                <option value="router">Router</option>
                <option value="switch">Switch</option>
                <option value="server">Server</option>
              </select>
            </label>
            <label>
              Initial status
              <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as DeviceStatus })}>
                <option value="online">Online</option>
                <option value="offline">Offline</option>
              </select>
            </label>
          </div>
          <label>
            IPv4 address
            <input
              required
              placeholder="192.168.1.1"
              inputMode="decimal"
              value={form.ip_address}
              onChange={(e) => setForm({ ...form, ip_address: e.target.value })}
            />
          </label>

          {error && (
            <p className="inline-error" role="alert">
              {error}
            </p>
          )}

          <div className="modal-actions">
            <button type="button" className="btn ghost" onClick={onClose} disabled={submitting}>
              Cancel
            </button>
            <button type="submit" className="btn primary" disabled={submitting}>
              {submitting ? "Adding…" : "Add device"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
