import type { DeviceType, Item } from "../api/items";
import { PulseIcon } from "./Icons";

const TYPES: { type: DeviceType; label: string }[] = [
  { type: "router", label: "Routers" },
  { type: "switch", label: "Switches" },
  { type: "server", label: "Servers" },
];

export default function NetworkPulse({ devices, loading }: { devices: Item[]; loading: boolean }) {
  const total = devices.length;
  const online = devices.filter((d) => d.status === "online").length;
  const pct = total ? Math.round((online / total) * 100) : 0;
  const tone = !total ? "idle" : pct === 100 ? "good" : pct >= 50 ? "warn" : "bad";

  return (
    <section className="card pad">
      <div className="card-head">
        <div>
          <p className="eyebrow">Current state</p>
          <h2>Network pulse</h2>
        </div>
        <span className="soft-icon">
          <PulseIcon />
        </span>
      </div>

      {loading ? (
        <span className="skeleton block" />
      ) : (
        <>
          <div className="pulse-value">
            <span className="big">{pct}</span>
            <span className="pct">%</span>
            <span className="muted">devices online</span>
          </div>
          <div className={`meter ${tone}`}>
            <span style={{ width: `${pct}%` }} />
          </div>

          <ul className="breakdown">
            {TYPES.map(({ type, label }) => {
              const ofType = devices.filter((d) => d.device_type === type);
              const up = ofType.filter((d) => d.status === "online").length;
              return (
                <li key={type}>
                  <span>{label}</span>
                  <span className="muted">
                    {up}/{ofType.length} online
                  </span>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}
