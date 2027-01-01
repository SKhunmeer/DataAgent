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

export const AUTH_EXPIRED_EVENT = "datasentinel:auth-expired";
const REQUEST_TIMEOUT_MS = 30_000;

interface ErrorEnvelope {
  error?: { code?: string; message?: string; details?: unknown };
  detail?: string;
}

interface ValidationIssue {
  loc?: unknown;
  msg?: unknown;
}

function validationMessage(details: unknown): string | null {
  if (typeof details !== "object" || details === null) return null;
  const errors = (details as { errors?: unknown }).errors;
  if (!Array.isArray(errors) || errors.length === 0) return null;
  const parts: string[] = [];
  for (const raw of errors.slice(0, 3)) {
    if (typeof raw !== "object" || raw === null) continue;
    const issue = raw as ValidationIssue;
    const location = Array.isArray(issue.loc)
      ? issue.loc
          .filter((part) => part !== "body" && part !== "query" && part !== "path")
          .map(String)
          .join(".")
      : "";
    const message = typeof issue.msg === "string" ? issue.msg : "Invalid value.";
    parts.push(location ? `${location}: ${message}` : message);
  }
  return parts.length > 0 ? `Please check the form: ${parts.join("; ")}.` : null;
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
  authPath: string | null,
): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers,
      credentials: "same-origin",
      cache: "no-store",
      signal: init.signal ?? controller.signal,
    });
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === "AbortError") {
      if (init.signal?.aborted) throw caught;
      throw new ApiError(
        "The request timed out. Check the connection and try again.",
        0,
        "request_timeout",
        undefined,
      );
    }
    throw new ApiError(
      "Cannot reach the server. Check the connection and try again.",
      0,
      "network_error",
      undefined,
    );
  } finally {
    clearTimeout(timeout);
  }

  if (
    response.status === 401 &&
    authPath !== null &&
    authPath !== "/auth/login" &&
    authPath !== "/auth/register" &&
    authPath !== "/auth/me" &&
    typeof window !== "undefined"
  ) {
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
  }

  if (response.status === 204) {
    return undefined as T;
  }
  const contentType = response.headers.get("content-type") ?? "";
  let payload: unknown;
  if (contentType.includes("application/json")) {
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
  } else {
    payload = await response.text();
  }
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

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  return requestJson<T>(`/api/v1${path}`, init, path);
}

/** Same error handling and credentials, for same-origin Next route handlers. */
export async function apiFetchRoot<T>(path: string, init: RequestInit = {}): Promise<T> {
  return requestJson<T>(path, init, null);
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) {
      if (error.code === "invalid_credentials") return error.message;
      return "Your session has expired. Please sign in again.";
    }
    if (error.status === 403) {
      return error.code === "insufficient_role"
        ? "You do not have permission for this action."
        : error.message || "You do not have permission for this action.";
    }
    if (error.status === 404) {
      return "The requested item was not found, or you do not have access to it.";
    }
    if (error.status === 409) {
      return error.message || "The request conflicts with the current state.";
    }
    if (error.status === 422) {
      if (error.code === "validation_error") {
        return validationMessage(error.details) ?? "Please check the form fields and try again.";
      }
      return error.message || "The request contains invalid data.";
    }
    if (error.status === 429) {
      const details = error.details;
      let retryAfter: number | null = null;
      if (typeof details === "object" && details !== null) {
        const value = (details as { retry_after_seconds?: unknown }).retry_after_seconds;
        if (typeof value === "number" && Number.isFinite(value)) retryAfter = value;
      }
      return retryAfter
        ? `Too many requests. Try again in ${Math.max(1, Math.ceil(retryAfter))} seconds.`
        : error.message || "Too many requests. Try again shortly.";
    }
    if (error.status === 0) {
      return error.message;
    }
    if (error.status >= 500 || error.code === "backend_unreachable") {
      const generic = `Request failed with status ${error.status}.`;
      return error.message && error.message !== generic
        ? error.message
        : "The server is temporarily unavailable. Try again in a moment.";
    }
    return error.message || "Something went wrong.";
  }
  if (error instanceof Error) {
    if (error.name === "AbortError") return "The request was cancelled.";
    return error.message;
  }
  return "Something went wrong.";
}
