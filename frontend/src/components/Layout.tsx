import type { ReactNode } from "react";
import { PAGE_TITLES, type Page } from "../navigation";
import { BellIcon, GridIcon, PulseIcon, RefreshIcon, WifiIcon } from "./Icons";

interface LayoutProps {
  page: Page;
  deviceCount: number;
  alertCount: number;
  connected: boolean;
  loading: boolean;
  refreshing: boolean;
  lastUpdated: Date | null;
  onRefresh: () => void;
  children: ReactNode;
}

const NAV: { page: Page; label: string; icon: ReactNode }[] = [
  { page: "overview", label: "Overview", icon: <GridIcon /> },
  { page: "devices", label: "Devices", icon: <WifiIcon /> },
  { page: "alerts", label: "Alerts", icon: <BellIcon /> },
];

export default function Layout({
  page,
  deviceCount,
  alertCount,
  connected,
  loading,
  refreshing,
  lastUpdated,
  onRefresh,
  children,
}: LayoutProps) {
  const counts: Partial<Record<Page, number>> = { devices: deviceCount, alerts: alertCount };
  const statusClass = loading ? "pending" : connected ? "ok" : "down";
  const statusText = loading ? "Connecting…" : connected ? "Connected" : "Connection issue";

  return (
    <div className="shell">
      <aside className="sidebar">
        <a className="brand" href="#/overview">
          <span className="brand-mark">
            <PulseIcon size={22} />
          </span>
          <span>
            <span className="brand-name">netpulse</span>
            <span className="brand-sub">Network operations</span>
          </span>
        </a>

        <p className="nav-heading">Workspace</p>
        <nav className="nav">
          {NAV.map((item) => (
            <a
              key={item.page}
              href={`#/${item.page}`}
              className={`nav-link${page === item.page ? " active" : ""}`}
              aria-current={page === item.page ? "page" : undefined}
            >
              {item.icon}
              <span>{item.label}</span>
              {counts[item.page] ? <span className="nav-count">{counts[item.page]}</span> : null}
            </a>
          ))}
        </nav>

        <div className="sidebar-foot">
          <span className={`dot ${statusClass}`} />
          API · {import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000"}
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div className="crumbs">
            <span>NetPulse</span>
            <span className="crumb-sep">/</span>
            <strong>{PAGE_TITLES[page]}</strong>
          </div>
          <div className="topbar-right">
            <span className={`conn ${statusClass}`} title={lastUpdated ? `Last updated ${lastUpdated.toLocaleTimeString()}` : undefined}>
              <span className={`dot ${statusClass}`} />
              {statusText}
            </span>
            <button className="icon-btn" onClick={onRefresh} disabled={refreshing} aria-label="Refresh data">
              <RefreshIcon className={refreshing ? "spin" : undefined} />
            </button>
          </div>
        </header>
        <div className="content">{children}</div>
      </div>
    </div>
  );
}
