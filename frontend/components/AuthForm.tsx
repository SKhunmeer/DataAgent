"use client";

import { FormEvent, useState } from "react";

import { apiFetch, errorMessage } from "@/lib/api";
import type { AuthResponse } from "@/lib/types";

interface AuthFormProps {
  onAuthenticated: (auth: AuthResponse) => void;
  notice?: string | null;
}

export function AuthForm({ onAuthenticated, notice = null }: AuthFormProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const payload =
        mode === "login"
          ? { email, password }
          : { email, password, display_name: displayName, organization_name: organizationName };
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
    <main className="flex flex-1 items-center justify-center px-6 py-16">
      <div className="w-full max-w-md rounded-xl border border-zinc-200 bg-white p-8 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-widest text-blue-700">
          DataSentinel
        </p>
        <h1 className="mt-2 text-2xl font-semibold text-zinc-900">
          {mode === "login" ? "Sign in" : "Create your workspace"}
        </h1>
        <p className="mt-1 text-sm text-zinc-600">
          Investigate failed data pipelines with grounded evidence.
        </p>
        {notice ? (
          <p role="status" className="mt-4 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
            {notice}
          </p>
        ) : null}

        <form onSubmit={handleSubmit} className="mt-6 space-y-4">
          <label className="block text-sm font-medium text-zinc-800">
            Email
            <input
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
            />
          </label>
          <label className="block text-sm font-medium text-zinc-800">
            Password
            <input
              type="password"
              required
              minLength={mode === "register" ? 12 : 1}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
            />
            {mode === "register" ? (
              <span className="mt-1 block text-xs font-normal text-zinc-500">
                Use at least 12 characters.
              </span>
            ) : null}
          </label>
          {mode === "register" ? (
            <>
              <label className="block text-sm font-medium text-zinc-800">
                Display name
                <input
                  required
                  value={displayName}
                  onChange={(event) => setDisplayName(event.target.value)}
                  className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
                />
              </label>
              <label className="block text-sm font-medium text-zinc-800">
                Organization name
                <input
                  required
                  value={organizationName}
                  onChange={(event) => setOrganizationName(event.target.value)}
                  className="mt-1 w-full rounded-md border border-zinc-300 px-3 py-2 text-zinc-900 outline-none focus:border-blue-500"
                />
              </label>
            </>
          ) : null}
          {error ? (
            <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          ) : null}
          <button
            type="submit"
            disabled={busy}
            className="w-full rounded-md bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
          >
            {busy ? "Working..." : mode === "login" ? "Sign in" : "Create workspace"}
          </button>
        </form>

        <button
          type="button"
          onClick={() => {
            setMode(mode === "login" ? "register" : "login");
            setError(null);
          }}
          className="mt-4 w-full text-center text-sm text-blue-700 hover:underline"
        >
          {mode === "login"
            ? "New here? Create a workspace"
            : "Already have an account? Sign in"}
        </button>
      </div>
    </main>
  );
}
