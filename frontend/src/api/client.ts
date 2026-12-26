import { authHeaders, markExpired } from "../auth";
import { config } from "../config";
import type {
  AuditEvent, CaseSummary, Disposition, DocumentOut, DocumentsOut, EvidenceOut, ReportRecord, Review, ReviewAction, Run, RunDetail, UploadTicket,
} from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId: string | null,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`${config.apiBase}${path}`, {
      ...init,
      headers: { ...authHeaders(), ...(init.body ? { "content-type": "application/json" } : {}), ...(init.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "NETWORK", "The service could not be reached. Check your connection and retry.", null);
  }
  const rid = r.headers.get("x-request-id");
  if (r.status === 401) {
    markExpired();
    throw new ApiError(401, "UNAUTHENTICATED", "Your session has expired. Sign in again.", rid);
  }
  if (!r.ok) {
    let code = "HTTP_ERROR";
    let message = `Request failed (${r.status}).`;
    try {
      const body = (await r.json()) as { error?: { code: string; message: string } };
      if (body.error) {
        code = body.error.code;
        message = body.error.message;
      }
    } catch {
      /* non-JSON error body */
    }
    if (r.status === 429 && code === "HTTP_ERROR") message = "Too many requests. Wait a moment and retry.";
    throw new ApiError(r.status, code, message, rid);
  }
  return r.json() as Promise<T>;
}

const enc = encodeURIComponent;

export const api = {
  listCases: () => request<{ cases: CaseSummary[] }>("/cases").then((r) => r.cases),
  createCase: (name: string) => request<CaseSummary>("/cases", { method: "POST", body: JSON.stringify({ name }) }),
  documents: (caseId: string) => request<DocumentsOut>(`/cases/${enc(caseId)}/documents`),
  requestUploads: (caseId: string, files: { filename: string; content_type: string; size: number }[]) =>
    request<{ uploads: UploadTicket[] }>(`/cases/${enc(caseId)}/uploads`, { method: "POST", body: JSON.stringify({ files }) }).then(
      (r) => r.uploads,
    ),
  completeUploads: (caseId: string, uploadIds: string[]) =>
    request<{ receipts: DocumentOut[] }>(`/cases/${enc(caseId)}/uploads/complete`, {
      method: "POST",
      body: JSON.stringify({ upload_ids: uploadIds }),
    }).then((r) => r.receipts),
  listRuns: (caseId: string) => request<{ runs: Run[] }>(`/cases/${enc(caseId)}/runs`).then((r) => r.runs),
  startRun: (caseId: string, idempotencyKey: string) =>
    request<Run>(`/cases/${enc(caseId)}/runs`, { method: "POST", headers: { "idempotency-key": idempotencyKey } }),
  run: (caseId: string, runId: string) => request<RunDetail>(`/cases/${enc(caseId)}/runs/${enc(runId)}`),
  evidence: (caseId: string, runId: string, eid: string) =>
    request<EvidenceOut>(`/cases/${enc(caseId)}/runs/${enc(runId)}/evidence/${enc(eid)}`),
  reviews: (caseId: string, runId: string) =>
    request<{ reviews: Review[] }>(`/cases/${enc(caseId)}/reviews?run_id=${enc(runId)}`).then((r) => r.reviews),
  decide: (caseId: string, reviewId: string, action: ReviewAction, reason: string, expectedVersion: number) =>
    request<Review>(`/cases/${enc(caseId)}/reviews/${enc(reviewId)}/decisions`, {
      method: "POST",
      body: JSON.stringify({ action, reason, expected_version: expectedVersion }),
    }),
  disposition: (caseId: string, runId: string, disposition: Exclude<Disposition, "PENDING">, reason: string, expectedVersion: number) =>
    request<Run>(`/cases/${enc(caseId)}/runs/${enc(runId)}/disposition`, {
      method: "POST",
      body: JSON.stringify({ disposition, reason, expected_version: expectedVersion }),
    }),
  audit: (caseId: string, cursor?: string) =>
    request<{ events: AuditEvent[]; next_cursor: string | null }>(
      `/cases/${enc(caseId)}/audit?limit=25&newest_first=true${cursor ? `&cursor=${enc(cursor)}` : ""}`,
    ),
  report: (caseId: string, runId: string) => request<ReportRecord>(`/cases/${enc(caseId)}/runs/${enc(runId)}/report`),
};

/** Upload one file to a presigned form (S3 or the local stand-in) with progress. Never logs the URL. */
export function uploadToSignedForm(ticket: UploadTicket, file: File, onProgress: (pct: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    Object.entries(ticket.fields).forEach(([k, v]) => form.append(k, v));
    form.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", ticket.url);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(`Upload rejected (${xhr.status}). Retry the file.`));
    xhr.onerror = () => reject(new Error("Upload failed due to a network error. Retry the file."));
    xhr.send(form);
  });
}
