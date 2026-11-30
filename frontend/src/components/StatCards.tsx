import type { ReactNode } from "react";
import type { Item } from "../api/items";
import { BellIcon, CheckIcon, WarningIcon, WifiIcon } from "./Icons";

interface StatCardsProps {
  devices: Item[];
  alertCount: number;
  loading: boolean;
}

export default function StatCards({ devices, alertCount, loading }: StatCardsProps) {
  const total = devices.length;
  const online = devices.filter((d) => d.status === "online").length;
  const offline = total - online;
  const pct = total ? Math.round((online / total) * 100) : 0;

  const cards: { label: string; value: number; hint: string; tone: string; icon: ReactNode }[] = [
    { label: "Total devices", value: total, hint: "Registered inventory", tone: "blue", icon: <WifiIcon /> },
    { label: "Online", value: online, hint: total ? `${pct}% of devices` : "No devices yet", tone: "green", icon: <CheckIcon /> },
    { label: "Offline", value: offline, hint: offline ? "Requires attention" : "All clear", tone: "red", icon: <WarningIcon /> },
    { label: "Alerts", value: alertCount, hint: "Recorded transitions", tone: "amber", icon: <BellIcon /> },
  ];

  return (
    <section className="card stats">
      {cards.map((c) => (
        <div className="stat" key={c.label}>
          <div className="stat-head">
            <span className={`stat-icon ${c.tone}`}>{c.icon}</span>
            {c.label}
          </div>
          <div className="stat-value">{loading ? <span className="skeleton w-40" /> : c.value}</div>
          <div className="stat-hint">{c.hint}</div>
        </div>
      ))}
    </section>
  );
}
