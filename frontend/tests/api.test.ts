import assert from "node:assert/strict";
import test from "node:test";

import { ApiError, AUTH_EXPIRED_EVENT, apiFetch, errorMessage } from "../lib/api";

const originalFetch = globalThis.fetch;

test.afterEach(() => {
  globalThis.fetch = originalFetch;
});

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

test("apiFetch sends same-origin JSON requests and handles 204 responses", async () => {
  const calls: { input: RequestInfo | URL; init?: RequestInit }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ input, init });
    return new Response(null, { status: 204 });
  }) as typeof fetch;

  const result = await apiFetch<void>("/incidents", { method: "POST", body: "{}" });
  assert.equal(result, undefined);
  assert.equal(String(calls[0].input), "/api/v1/incidents");
  assert.equal(calls[0].init?.credentials, "same-origin");
  assert.equal(calls[0].init?.cache, "no-store");
  const headers = new Headers(calls[0].init?.headers);
  assert.equal(headers.get("content-type"), "application/json");
});

test("apiFetch parses the backend error envelope and formats validation details", async () => {
  globalThis.fetch = (async () =>
    jsonResponse(
      {
        error: {
          code: "validation_error",
          message: "Request validation failed.",
          details: {
            errors: [
              { loc: ["body", "password"], msg: "String should have at least 12 characters" },
            ],
          },
        },
      },
      422,
    )) as typeof fetch;

  await assert.rejects(
    () => apiFetch("/auth/register", { method: "POST", body: "{}" }),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 422);
      assert.equal(error.code, "validation_error");
      assert.equal(
        errorMessage(error),
        "Please check the form: password: String should have at least 12 characters.",
      );
      return true;
    },
  );
});

test("apiFetch reports invalid login separately from an expired session", async () => {
  globalThis.fetch = (async () =>
    jsonResponse(
      {
        error: {
          code: "invalid_credentials",
          message: "Invalid email or password.",
          details: {},
        },
      },
      401,
    )) as typeof fetch;

  await assert.rejects(
    () => apiFetch("/auth/login", { method: "POST", body: "{}" }),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 401);
      assert.equal(errorMessage(error), "Invalid email or password.");
      return true;
    },
  );

  globalThis.fetch = (async () =>
    jsonResponse(
      {
        error: {
          code: "invalid_session",
          message: "Session is invalid or expired.",
          details: {},
        },
      },
      401,
    )) as typeof fetch;

  await assert.rejects(
    () => apiFetch("/incidents"),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(errorMessage(error), "Your session has expired. Please sign in again.");
      return true;
    },
  );
});

test("apiFetch emits an auth-expired event for protected 401 responses only", async () => {
  const target = new EventTarget();
  const globalWithWindow = globalThis as unknown as { window?: EventTarget };
  globalWithWindow.window = target;
  let expiredEvents = 0;
  target.addEventListener(AUTH_EXPIRED_EVENT, () => {
    expiredEvents += 1;
  });
  try {
    globalThis.fetch = (async () =>
      jsonResponse(
        { error: { code: "invalid_session", message: "Expired.", details: {} } },
        401,
      )) as typeof fetch;
    await assert.rejects(() => apiFetch("/incidents"));
    assert.equal(expiredEvents, 1);

    await assert.rejects(() => apiFetch("/auth/login", { method: "POST", body: "{}" }));
    assert.equal(expiredEvents, 1);
    await assert.rejects(() => apiFetch("/auth/me"));
    assert.equal(expiredEvents, 1);
  } finally {
    delete globalWithWindow.window;
  }
});

test("errorMessage gives clear text for auth, conflict, rate limit, server and network errors", () => {
  assert.equal(
    errorMessage(new ApiError("Forbidden", 403, "insufficient_role", undefined)),
    "You do not have permission for this action.",
  );
  assert.equal(
    errorMessage(new ApiError("Already exists.", 409, "email_taken", undefined)),
    "Already exists.",
  );
  assert.equal(
    errorMessage(new ApiError("Too many requests.", 429, "rate_limited", { retry_after_seconds: 12 })),
    "Too many requests. Try again in 12 seconds.",
  );
  assert.equal(
    errorMessage(new ApiError("The backend service is not reachable.", 502, "backend_unreachable", undefined)),
    "The backend service is not reachable.",
  );
  assert.equal(
    errorMessage(new ApiError("Internal", 500, "request_failed", undefined)),
    "Internal",
  );
  assert.equal(
    errorMessage(new ApiError("Cannot reach the server.", 0, "network_error", undefined)),
    "Cannot reach the server.",
  );
  assert.equal(
    errorMessage(new ApiError("Resource not found.", 404, "resource_not_found", undefined)),
    "The requested item was not found, or you do not have access to it.",
  );
});

test("apiFetch converts fetch failures into a retryable network error", async () => {
  globalThis.fetch = (async () => {
    throw new TypeError("fetch failed");
  }) as typeof fetch;

  await assert.rejects(
    () => apiFetch("/incidents"),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 0);
      assert.equal(error.code, "network_error");
      assert.equal(
        errorMessage(error),
        "Cannot reach the server. Check the connection and try again.",
      );
      return true;
    },
  );
});

test("apiFetch handles non-JSON error bodies without throwing a parse error", async () => {
  globalThis.fetch = (async () =>
    new Response("Internal Server Error", {
      status: 500,
      headers: { "content-type": "text/plain" },
    })) as typeof fetch;

  await assert.rejects(
    () => apiFetch("/incidents"),
    (error: unknown) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 500);
      assert.equal(error.code, "request_failed");
      assert.equal(
        errorMessage(error),
        "The server is temporarily unavailable. Try again in a moment.",
      );
      return true;
    },
  );
});
