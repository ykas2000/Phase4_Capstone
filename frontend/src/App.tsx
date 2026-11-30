import { useCallback, useEffect, useState } from "react";
import AddDeviceModal from "./components/AddDeviceModal";
import Layout from "./components/Layout";
import { useNetworkData } from "./hooks/useNetworkData";
import { PAGE_TITLES, type Page } from "./navigation";
import AlertsPage from "./pages/AlertsPage";
import ItemsPage from "./pages/ItemsPage";
import OverviewPage from "./pages/OverviewPage";

function pageFromHash(): Page {
  const key = window.location.hash.replace(/^#\/?/, "");
  return key in PAGE_TITLES ? (key as Page) : "overview";
}

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash);
  const [adding, setAdding] = useState(false);
  const data = useNetworkData();

  useEffect(() => {
    const onHash = () => setPage(pageFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    document.title = `NetPulse | ${PAGE_TITLES[page]}`;
  }, [page]);

  const openAdd = useCallback(() => setAdding(true), []);
  const closeAdd = useCallback(() => setAdding(false), []);

  return (
    <Layout
      page={page}
      deviceCount={data.devices.length}
      alertCount={data.alerts.length}
      connected={data.connected}
      loading={data.loading}
      refreshing={data.refreshing}
      lastUpdated={data.lastUpdated}
      onRefresh={() => void data.refresh()}
    >
      {page === "overview" && <OverviewPage data={data} onAddDevice={openAdd} />}
      {page === "devices" && <ItemsPage data={data} onAddDevice={openAdd} />}
      {page === "alerts" && <AlertsPage data={data} />}
      {adding && <AddDeviceModal onClose={closeAdd} onSubmit={data.addDevice} />}
    </Layout>
  );
}
