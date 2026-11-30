export type Page = "overview" | "devices" | "alerts";

export const PAGE_TITLES: Record<Page, string> = {
  overview: "Network overview",
  devices: "Devices",
  alerts: "Alerts",
};
