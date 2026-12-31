"use client";

import { useEffect, useState } from "react";

import { AuthForm } from "@/components/AuthForm";
import { IncidentsPanel } from "@/components/IncidentsPanel";
import { KnowledgePanel } from "@/components/KnowledgePanel";
import { PipelinesPanel } from "@/components/PipelinesPanel";
import { ApiError, AUTH_EXPIRED_EVENT, apiFetch, errorMessage } from "@/lib/api";
import type { AuthResponse } from "@/lib/types";

type Tab = "incidents" | "pipelines" | "knowledge";

const TABS: { id: Tab; label: string }[] = [
  { id: "incidents", label: "Incidents" },
  { id: "pipelines", label: "Pipelines" },
  { id: "knowledge", label: "Knowledge" },
];

async function loadCurrentAuth(): Promise<{
  auth: AuthResponse | null;
  error: string | null;
}> {
  try {
    const auth = await apiFetch<AuthResponse>("/auth/me");
    return { auth, error: null };
  } catch (caught) {
    if (caught instanceof ApiError && caught.status === 401) {
      return { auth: null, error: null };
    }
    return { auth: null, error: errorMessage(caught) };
  }
}

export default function Home() {
  const [auth, setAuth] = useState<AuthResponse | null>(null);
  const [checking, setChecking] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("incidents");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    void loadCurrentAuth().then((result) => {
      if (!active) return;
      if (result.error !== null) {
        setBootError(result.error);
      } else {
        setAuth(result.auth);
        setAuthNotice(null);
      }
      setChecking(false);
    });
    return () => {
      active = false;
    };
  }, []);

  async function handleRetry() {
    setChecking(true);
    setBootError(null);
    const result = await loadCurrentAuth();
    if (result.error !== null) {
      setBootError(result.error);
    } else {
      setAuth(result.auth);
      setAuthNotice(null);
    }
    setChecking(false);
  }

  useEffect(() => {
    function handleExpired() {
      setAuth(null);
      setAuthNotice("Your session has expired. Please sign in again.");
      setTab("incidents");
      setError(null);
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired);
  }, []);

  async function handleLogout() {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch (caught) {
      if (!(caught instanceof ApiError) || caught.status !== 401) {
        setError(errorMessage(caught));
        return;
      }
    }
    setAuth(null);
    setAuthNotice(null);
    setTab("incidents");
    setError(null);
  }

  if (checking) {
    return (
      <main className="flex flex-1 items-center justify-center">
        <p className="text-sm text-zinc-600">Loading workspace...</p>
      </main>
    );
  }

  if (bootError !== null) {
    return (
      <main className="flex flex-1 items-center justify-center px-6 py-16">
        <div className="w-full max-w-md rounded-xl border border-red-200 bg-white p-8 shadow-sm">
          <h1 className="text-lg font-semibold text-zinc-900">Unable to load the workspace</h1>
          <p role="alert" className="mt-2 text-sm text-red-700">
            {bootError}
          </p>
          <button
            type="button"
            onClick={() => void handleRetry()}
            className="mt-4 rounded-md bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800"
          >
            Try again
          </button>
        </div>
      </main>
    );
  }

  if (auth === null) {
    return (
      <AuthForm
        notice={authNotice}
        onAuthenticated={(result) => {
          setAuth(result);
          setAuthNotice(null);
          setError(null);
        }}
      />
    );
  }

  const canWrite = auth.role === "owner" || auth.role === "admin";

  return (
    <>
      <header className="border-b border-zinc-200 bg-white">
        <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6">
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-blue-700">
              DataSentinel
            </p>
            <h1 className="text-lg font-semibold text-zinc-900">
              {auth.organization.name}
            </h1>
          </div>
          <div className="flex items-center gap-3 text-sm">
            <span className="text-zinc-600">
              {auth.user.display_name} ({auth.role})
            </span>
            <button
              type="button"
              onClick={() => void handleLogout()}
              className="rounded-md border border-zinc-300 px-3 py-1.5 font-medium text-zinc-800 hover:bg-zinc-100"
            >
              Sign out
            </button>
          </div>
        </div>
        <nav className="mx-auto flex w-full max-w-6xl gap-1 px-4 sm:px-6">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`border-b-2 px-3 py-2 text-sm font-medium ${
                tab === item.id
                  ? "border-blue-700 text-blue-700"
                  : "border-transparent text-zinc-600 hover:text-zinc-900"
              }`}
            >
              {item.label}
            </button>
          ))}
        </nav>
      </header>

      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">
        {error ? (
          <p role="alert" className="mb-4 rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </p>
        ) : null}
        {tab === "incidents" ? <IncidentsPanel role={auth.role} /> : null}
        {tab === "pipelines" ? <PipelinesPanel canWrite={canWrite} /> : null}
        {tab === "knowledge" ? <KnowledgePanel canWrite={canWrite} /> : null}
      </main>
    </>
  );
}
