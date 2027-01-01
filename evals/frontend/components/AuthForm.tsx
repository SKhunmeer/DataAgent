"use client";

import { useState, type FormEvent } from "react";

import {
  ActivityIcon,
  KnowledgeIcon,
  LogoMark,
  ShieldIcon,
  SparkIcon,
} from "@/components/icons";
import { Button, ErrorAlert, NoticeBanner, Spinner, inputClass, labelClass } from "@/components/ui";
import { apiFetch, errorMessage } from "@/lib/api";
import type { AuthResponse } from "@/lib/types";

type Mode = "login" | "register";

export function AuthForm({
  notice,
  onAuthenticated,
}: {
  notice: string | null;
  onAuthenticated: (auth: AuthResponse) => void;
}) {
  const [mode, setMode] = useState<Mode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function switchMode(next: Mode) {
    setMode(next);
    setError(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (mode === "register" && password.length < 12) {
      setError("Password must be at least 12 characters.");
      return;
    }
    setBusy(true);
    try {
      const payload =
        mode === "login"
          ? { email, password }
          : {
              email,
              password,
              display_name: displayName,
              organization_name: organizationName,
            };
      const auth = await apiFetch<AuthResponse>(`/auth/${mode}`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onAuthenticated(auth);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen bg-white lg:grid-cols-[minmax(0,1fr)_minmax(460px,0.85fr)]">
      <section className="relative hidden flex-col justify-between overflow-hidden bg-[#0b1220] px-10 py-10 text-white lg:flex xl:px-16">
        <div className="flex items-center gap-3">
          <LogoMark className="h-9 w-9" />
          <div>
            <p className="text-base font-semibold tracking-wide">DataAgent</p>
            <p className="text-xs text-slate-400">Pipeline incident intelligence</p>
          </div>
        </div>

        <div className="max-w-lg">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-blue-400">
            Investigate with evidence
          </p>
          <h1 className="mt-3 text-4xl font-semibold leading-tight tracking-tight">
            Turn failed data pipelines into grounded, reviewable incident reports.
          </h1>
          <p className="mt-4 text-base leading-7 text-slate-400">
            Connect pipeline metadata, attach technical evidence, and run AI-assisted
            investigations that separate verified facts from model-generated conclusions.
          </p>

          <div className="mt-8 space-y-4 border-t border-white/10 pt-8">
            <div className="flex gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-blue-300">
                <ActivityIcon className="h-4.5 w-4.5" />
              </div>
              <div>
                <p className="text-sm font-medium text-slate-100">Operational incident workflow</p>
                <p className="mt-0.5 text-sm leading-6 text-slate-400">
                  Track pipeline failures through evidence collection, investigation, and
                  resolution.
                </p>
              </div>
            </div>
            <div className="flex gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-blue-300">
                <KnowledgeIcon className="h-4.5 w-4.5" />
              </div>
              <div>
                <p className="text-sm font-medium text-slate-100">Historical knowledge context</p>
                <p className="mt-0.5 text-sm leading-6 text-slate-400">
                  Ingest runbooks and schema docs, inspect indexed chunks, and cite them
                  transparently.
                </p>
              </div>
            </div>
            <div className="flex gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-blue-300">
                <ShieldIcon className="h-4.5 w-4.5" />
              </div>
              <div>
                <p className="text-sm font-medium text-slate-100">Workspace-scoped security</p>
                <p className="mt-0.5 text-sm leading-6 text-slate-400">
                  HttpOnly sessions, tenant isolation, and owner/admin controls for write actions.
                </p>
              </div>
            </div>
          </div>
        </div>

        <p className="text-xs text-slate-600">
          DataAgent · AI-assisted data pipeline incident investigation
        </p>
      </section>

      <section className="flex items-center justify-center px-5 py-10 sm:px-8">
        <div className="w-full max-w-md">
          <div className="mb-8 flex items-center gap-3 lg:hidden">
            <LogoMark className="h-9 w-9" />
            <div>
              <p className="text-base font-semibold text-slate-900">DataAgent</p>
              <p className="text-xs text-slate-500">Pipeline incident intelligence</p>
            </div>
          </div>

          <div className="mb-6">
            <p className="text-xs font-semibold uppercase tracking-[0.14em] text-blue-600">
              {mode === "login" ? "Welcome back" : "Get started"}
            </p>
            <h2 className="mt-1.5 text-2xl font-semibold tracking-tight text-slate-900">
              {mode === "login" ? "Sign in to your workspace" : "Create your workspace"}
            </h2>
            <p className="mt-1.5 text-sm leading-6 text-slate-600">
              {mode === "login"
                ? "Use your account credentials to access DataAgent."
                : "Set up an organization, owner account, and isolated workspace."}
            </p>
          </div>

          {notice ? <NoticeBanner tone="info" className="mb-4">{notice}</NoticeBanner> : null}

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <label className={labelClass}>
              Work email
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@company.com"
                className={inputClass}
              />
            </label>

            <label className={labelClass}>
              Password
              <input
                type="password"
                required
                minLength={mode === "register" ? 12 : 1}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder={mode === "register" ? "At least 12 characters" : "Your password"}
                className={inputClass}
              />
              {mode === "register" ? (
                <span className="mt-1 block text-xs font-normal text-slate-500">
                  Use at least 12 characters.
                </span>
              ) : null}
            </label>

            {mode === "register" ? (
              <>
                <label className={labelClass}>
                  Display name
                  <input
                    required
                    autoComplete="name"
                    value={displayName}
                    onChange={(event) => setDisplayName(event.target.value)}
                    placeholder="Alex Rivera"
                    className={inputClass}
                  />
                </label>
                <label className={labelClass}>
                  Organization name
                  <input
                    required
                    autoComplete="organization"
                    value={organizationName}
                    onChange={(event) => setOrganizationName(event.target.value)}
                    placeholder="Acme Data Team"
                    className={inputClass}
                  />
                </label>
              </>
            ) : null}

            {error ? <ErrorAlert>{error}</ErrorAlert> : null}

            <Button type="submit" variant="primary" disabled={busy} className="w-full">
              {busy ? <Spinner /> : <SparkIcon className="h-4 w-4" />}
              {busy ? "Working..." : mode === "login" ? "Sign in" : "Create workspace"}
            </Button>
          </form>

          <div className="mt-6 border-t border-slate-200 pt-5 text-center text-sm text-slate-600">
            {mode === "login" ? "New to DataAgent?" : "Already have an account?"}{" "}
            <button
              type="button"
              onClick={() => switchMode(mode === "login" ? "register" : "login")}
              className="font-medium text-blue-600 hover:text-blue-700 hover:underline"
            >
              {mode === "login" ? "Create a workspace" : "Sign in"}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
