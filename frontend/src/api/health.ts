import { apiGet } from "./client";

// Mirrors HealthResponse in app/models.py.
export interface Health {
  status: "ok";
}

export function getHealth(): Promise<Health> {
  return apiGet<Health>("/health");
}
