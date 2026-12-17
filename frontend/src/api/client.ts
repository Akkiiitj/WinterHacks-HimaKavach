import type { InvestigationReport } from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || "";

export async function createInvestigation(params: {
  qrFile?: File | null;
  upiUri?: string;
  campaignUrl?: string;
  userObservedScreenText?: string;
}): Promise<InvestigationReport> {
  const form = new FormData();
  if (params.qrFile) {
    form.append("qr_image", params.qrFile);
  }
  if (params.upiUri?.trim()) {
    form.append("upi_uri", params.upiUri.trim());
  }
  if (params.campaignUrl?.trim()) {
    form.append("campaign_url", params.campaignUrl.trim());
  }
  if (params.userObservedScreenText?.trim()) {
    form.append("user_observed_screen_text", params.userObservedScreenText.trim());
  }

  const resp = await fetch(`${API_BASE}/api/v1/investigations`, {
    method: "POST",
    body: form,
  });

  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
    throw new Error(err.detail || `Investigation failed (HTTP ${resp.status})`);
  }

  return resp.json();
}

export async function getInvestigation(investigationId: string): Promise<InvestigationReport> {
  const resp = await fetch(`${API_BASE}/api/v1/investigations/${encodeURIComponent(investigationId)}`);

  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
    throw new Error(err.detail || `Could not load report (HTTP ${resp.status})`);
  }

  return resp.json();
}
