import { useCallback, useEffect, useRef, useState } from "react";
import { listAlerts, type Alert } from "../api/alerts";
import { getHealth } from "../api/health";
import {
  createItem,
  deleteItem,
  listItems,
  updateItemStatus,
  type DeviceStatus,
  type Item,
  type ItemCreate,
} from "../api/items";

const POLL_INTERVAL_MS = 15000;

function message(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

export interface NetworkData {
  devices: Item[];
  alerts: Alert[];
  loading: boolean;
  refreshing: boolean;
  error: string | null;
  connected: boolean;
  lastUpdated: Date | null;
  refresh: () => Promise<void>;
  dismissError: () => void;
  addDevice: (payload: ItemCreate) => Promise<Item>;
  removeDevice: (deviceId: string) => Promise<void>;
  setDeviceStatus: (deviceId: string, status: DeviceStatus) => Promise<void>;
}

export function useNetworkData(): NetworkData {
  const [devices, setDevices] = useState<Item[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const firstLoad = useRef(true);

  const refresh = useCallback(async () => {
    if (!firstLoad.current) setRefreshing(true);
    try {
      const [, deviceList, alertList] = await Promise.all([getHealth(), listItems(), listAlerts()]);
      setDevices(deviceList);
      setAlerts(alertList);
      setConnected(true);
      setError(null);
      setLastUpdated(new Date());
    } catch (err) {
      setConnected(false);
      setError(message(err, "Failed to load network data"));
    } finally {
      firstLoad.current = false;
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    // Polling the backend is an external-system sync; state is only set after the fetch resolves.
    // oxlint-disable-next-line react/set-state-in-effect
    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const addDevice = useCallback(async (payload: ItemCreate) => {
    const created = await createItem(payload);
    setDevices((prev) => [...prev, created]);
    return created;
  }, []);

  const removeDevice = useCallback(async (deviceId: string) => {
    await deleteItem(deviceId);
    setDevices((prev) => prev.filter((d) => d.device_id !== deviceId));
  }, []);

  const setDeviceStatus = useCallback(async (deviceId: string, status: DeviceStatus) => {
    const updated = await updateItemStatus(deviceId, status);
    setDevices((prev) => prev.map((d) => (d.device_id === deviceId ? updated : d)));
    // Going offline creates an alert server-side.
    if (status === "offline") setAlerts(await listAlerts());
  }, []);

  return {
    devices,
    alerts,
    loading,
    refreshing,
    error,
    connected,
    lastUpdated,
    refresh,
    dismissError: () => setError(null),
    addDevice,
    removeDevice,
    setDeviceStatus,
  };
}
