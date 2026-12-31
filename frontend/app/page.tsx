"use client";

import { useEffect, useState } from "react";

import { AuthForm } from "@/components/AuthForm";
import { IncidentsPanel } from "@/components/IncidentsPanel";
import { KnowledgePanel } from "@/components/KnowledgePanel";
import { PipelinesPanel } from "@/components/PipelinesPanel";
import { apiFetch, errorMessage } from "@/lib/api";
import type { AuthResponse } from "@/lib/types";

type Tab = "incidents" | "pipelines" | "knowledge";

const TABS: { id: Tab; label: string }[] = [
  { id: "incidents", label: "Incidents" },
  { id: "pipelines", label: "Pipelines" },
  { id: "knowledge", label: "Knowledge" },
];

export default function Home() {
  const [auth, setAuth] = useState<AuthResponse | null>(null);
  const [checking, setChecking] = useState(true);
  const [tab, setTab] = useState<Tab>("incidents");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    apiFetch<AuthResponse>("/auth/me")
      .then((result) => {
        if (active) setAuth(result);
      })
      .catch(() => {
        if (active) setAuth(null);
      })
      .finally(() => {
        if (active) setChecking(false);
      });
    return () => {
      active = false;
    };
  }, []);

  async function handleLogout() {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch (caught) {
      setError(errorMessage(caught));
      return;
    }
    setAuth(null);
    setTab("incidents");
  }

  if (checking) {
    return (
      <main className="flex flex-1 items-center justify-center">
        <p className="text-sm text-zinc-600">Loading workspace...</p>
      </main>
    );
  }

  if (auth === null) {
    return <AuthForm onAuthenticated={setAuth} />;
  }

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
        {tab === "incidents" ? <IncidentsPanel /> : null}
        {tab === "pipelines" ? <PipelinesPanel /> : null}
        {tab === "knowledge" ? <KnowledgePanel /> : null}
      </main>
    </>
  );
}
