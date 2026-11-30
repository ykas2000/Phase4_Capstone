import { apiGet } from "./client";

// Mirrors AlertResponse in app/models.py.
export interface Alert {
  device_id: string;
  message: string;
  timestamp: string;
}

export function listAlerts(): Promise<Alert[]> {
  return apiGet<Alert[]>("/alerts");
}
