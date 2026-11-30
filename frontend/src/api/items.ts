import { apiDelete, apiGet, apiPatch, apiPost } from "./client";

// Mirrors app/models.py (DeviceCreate / DeviceResponse); the backend resource is /devices.
export type DeviceType = "router" | "switch" | "server";
export type DeviceStatus = "online" | "offline";

export interface ItemCreate {
  device_id?: string;
  name: string;
  device_type: DeviceType;
  ip_address: string;
  status?: DeviceStatus;
}

export interface Item {
  device_id: string;
  name: string;
  device_type: DeviceType;
  ip_address: string;
  status: DeviceStatus;
}

export function listItems(): Promise<Item[]> {
  return apiGet<Item[]>("/devices");
}

export function createItem(payload: ItemCreate): Promise<Item> {
  return apiPost<Item>("/devices", payload);
}

export function deleteItem(deviceId: string): Promise<void> {
  return apiDelete(`/devices/${encodeURIComponent(deviceId)}`);
}

export function updateItemStatus(deviceId: string, status: DeviceStatus): Promise<Item> {
  return apiPatch<Item>(`/devices/${encodeURIComponent(deviceId)}/status`, { status });
}
