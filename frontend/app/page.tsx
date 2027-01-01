"use client";

import { useEffect, useState } from "react";

import { AppShell, type AppView } from "@/components/AppShell";
import { AuthForm } from "@/components/AuthForm";
import { EvaluationPanel } from "@/components/EvaluationPanel";
import { IncidentsPanel } from "@/components/IncidentsPanel";
import { KnowledgePanel } from "@/components/KnowledgePanel";
import { LogoMark } from "@/components/icons";
import { OverviewPanel } from "@/components/OverviewPanel";
import { PipelinesPanel } from "@/components/PipelinesPanel";
import { Button, ErrorAlert, Spinner } from "@/components/ui";
import { ApiError, AUTH_EXPIRED_EVENT, apiFetch, errorMessage } from "@/lib/api";
import type { AuthResponse } from "@/lib/types";

const VIEW_IDS: AppView[] = ["overview", "incidents", "pipelines", "knowledge", "evaluation"];

function readViewFromHash(): AppView | null {
  if (typeof window === "undefined") return null;
  const hash = window.location.hash.replace(/^#\/?/, "");
  return VIEW_IDS.includes(hash as AppView) ? (hash as AppView) : null;
}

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
  const [view, setView] = useState<AppView>("overview");
  const [incidentFocus, setIncidentFocus] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);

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

  useEffect(() => {
    const timer = setTimeout(() => {
      const initial = readViewFromHash();
      if (initial) setView(initial);
    }, 0);

    function handleHashChange() {
      const next = readViewFromHash();
      if (next) {
        setView(next);
        setIncidentFocus(null);
      }
    }
    window.addEventListener("hashchange", handleHashChange);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("hashchange", handleHashChange);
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
      setView("overview");
      setIncidentFocus(null);
      setActionError(null);
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired);
  }, []);

  function navigate(next: AppView) {
    setView(next);
    if (next !== "incidents") setIncidentFocus(null);
    setActionError(null);
    if (typeof window !== "undefined") {
      window.history.replaceState(null, "", `#${next}`);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  function openIncident(incidentId: string) {
    setIncidentFocus(incidentId);
    navigate("incidents");
  }

  async function handleLogout() {
    setLoggingOut(true);
    setActionError(null);
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch (caught) {
      if (!(caught instanceof ApiError) || caught.status !== 401) {
        setActionError(errorMessage(caught));
        setLoggingOut(false);
        return;
      }
    }
    setAuth(null);
    setAuthNotice(null);
    setView("overview");
    setIncidentFocus(null);
    setActionError(null);
    setLoggingOut(false);
  }

  if (checking) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-slate-50">
        <LogoMark className="h-10 w-10" />
        <div className="flex items-center gap-2 text-sm text-slate-600">
          <Spinner className="h-4 w-4 text-blue-600" />
          Loading workspace...
        </div>
      </main>
    );
  }

  if (bootError !== null) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-50 px-6 py-16">
        <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-7 shadow-sm">
          <LogoMark className="h-9 w-9" />
          <h1 className="mt-4 text-lg font-semibold text-slate-900">
            Unable to load the workspace
          </h1>
          <p role="alert" className="mt-2 text-sm leading-6 text-red-700">
            {bootError}
          </p>
          <div className="mt-5">
            <Button variant="primary" onClick={() => void handleRetry()}>
              Try again
            </Button>
          </div>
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
          setActionError(null);
          const initial = readViewFromHash();
          setView(initial ?? "overview");
        }}
      />
    );
  }

  const canWrite = auth.role === "owner" || auth.role === "admin";

  return (
    <AppShell
      auth={auth}
      activeView={view}
      onNavigate={navigate}
      onLogout={() => void handleLogout()}
      loggingOut={loggingOut}
    >
      {actionError ? (
        <ErrorAlert className="mb-5">{actionError}</ErrorAlert>
      ) : null}
      {view === "overview" ? (
        <OverviewPanel onNavigate={navigate} onOpenIncident={openIncident} />
      ) : null}
      {view === "incidents" ? (
        <IncidentsPanel role={auth.role} initialIncidentId={incidentFocus} />
      ) : null}
      {view === "pipelines" ? (
        <PipelinesPanel canWrite={canWrite} onOpenIncident={openIncident} />
      ) : null}
      {view === "knowledge" ? <KnowledgePanel canWrite={canWrite} /> : null}
      {view === "evaluation" ? <EvaluationPanel /> : null}
    </AppShell>
  );
}
