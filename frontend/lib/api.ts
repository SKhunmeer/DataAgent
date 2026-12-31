export class ApiError extends Error {
  code: string;
  status: number;
  details: unknown;

  constructor(message: string, status: number, code: string, details: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string; details?: unknown };
  detail?: string;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  });
  if (response.status === 204) {
    return undefined as T;
  }
  const contentType = response.headers.get("content-type") ?? "";
  const payload: unknown = contentType.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    let message = `Request failed with status ${response.status}.`;
    let code = "request_failed";
    let details: unknown = payload;
    if (typeof payload === "object" && payload !== null) {
      const envelope = payload as ErrorEnvelope;
      if (envelope.error?.message) message = envelope.error.message;
      if (envelope.error?.code) code = envelope.error.code;
      if (envelope.error) details = envelope.error.details ?? payload;
      else if (envelope.detail) message = envelope.detail;
    }
    throw new ApiError(message, response.status, code, details);
  }
  return payload as T;
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.status === 401 ? "Please sign in again." : error.message;
  }
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}
