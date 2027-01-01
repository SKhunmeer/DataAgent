"use client";

import { useEffect, useState, type ReactNode } from "react";

import {
  CloseIcon,
  EvaluationIcon,
  IncidentsIcon,
  KnowledgeIcon,
  LogoMark,
  LogoutIcon,
  MenuIcon,
  OverviewIcon,
  PipelinesIcon,
  ShieldIcon,
} from "@/components/icons";
import { Badge, Button, cn } from "@/components/ui";
import type { AuthResponse } from "@/lib/types";

export type AppView = "overview" | "incidents" | "pipelines" | "knowledge" | "evaluation";

export const NAV_ITEMS: Array<{
  id: AppView;
  label: string;
  description: string;
  icon: (props: { className?: string }) => ReactNode;
}> = [
  {
    id: "overview",
    label: "Overview",
    description: "Workspace health",
    icon: OverviewIcon,
  },
  {
    id: "incidents",
    label: "Incidents",
    description: "Investigate failures",
    icon: IncidentsIcon,
  },
  {
    id: "pipelines",
    label: "Pipelines",
    description: "Data assets & tasks",
    icon: PipelinesIcon,
  },
  {
    id: "knowledge",
    label: "Knowledge",
    description: "Historical context",
    icon: KnowledgeIcon,
  },
  {
    id: "evaluation",
    label: "RAG evaluation",
    description: "Retrieval benchmarks",
    icon: EvaluationIcon,
  },
];

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "U";
  return parts
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
}

function roleTone(role: string): "blue" | "purple" | "slate" {
  if (role === "owner") return "purple";
  if (role === "admin") return "blue";
  return "slate";
}

export function AppShell({
  auth,
  activeView,
  onNavigate,
  onLogout,
  loggingOut,
  children,
}: {
  auth: AuthResponse;
  activeView: AppView;
  onNavigate: (view: AppView) => void;
  onLogout: () => void;
  loggingOut: boolean;
  children: ReactNode;
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const activeItem = NAV_ITEMS.find((item) => item.id === activeView) ?? NAV_ITEMS[0];

  useEffect(() => {
    if (!mobileOpen) return;
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") setMobileOpen(false);
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [mobileOpen]);

  const sidebar = (
    <div className="flex h-full flex-col bg-[#0b1220] text-slate-300">
      <div className="flex items-center justify-between px-5 pb-5 pt-5">
        <div className="flex items-center gap-2.5">
          <LogoMark className="h-8 w-8" />
          <div>
            <p className="text-sm font-semibold tracking-wide text-white">DataAgent</p>
            <p className="text-[11px] text-slate-400">Pipeline incident intelligence</p>
          </div>
        </div>
        <button
          type="button"
          className="rounded-md p-1.5 text-slate-400 hover:bg-white/10 hover:text-white lg:hidden"
          onClick={() => setMobileOpen(false)}
          aria-label="Close navigation"
        >
          <CloseIcon className="h-5 w-5" />
        </button>
      </div>

      <div className="mx-3 rounded-lg border border-white/10 bg-white/[0.04] px-3 py-3">
        <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-500">
          Workspace
        </p>
        <p className="mt-1 truncate text-sm font-medium text-slate-100">
          {auth.organization.name}
        </p>
        <div className="mt-1.5 flex items-center gap-2">
          <span className="truncate font-mono text-[11px] text-slate-500">
            {auth.organization.slug}
          </span>
          <Badge tone={roleTone(auth.role)} className="capitalize">
            {auth.role}
          </Badge>
        </div>
      </div>

      <nav className="mt-5 flex-1 space-y-0.5 px-3" aria-label="Primary navigation">
        <p className="px-2 pb-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-slate-600">
          Operations
        </p>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeView === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setMobileOpen(false);
                onNavigate(item.id);
              }}
              aria-current={active ? "page" : undefined}
              className={cn(
                "group flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left transition",
                active
                  ? "bg-white/10 text-white shadow-sm"
                  : "text-slate-400 hover:bg-white/[0.06] hover:text-slate-100",
              )}
            >
              <Icon
                className={cn(
                  "h-[18px] w-[18px] shrink-0",
                  active ? "text-blue-400" : "text-slate-500 group-hover:text-slate-300",
                )}
              />
              <span className="min-w-0">
                <span className="block text-sm font-medium">{item.label}</span>
                <span
                  className={cn(
                    "block text-[11px]",
                    active ? "text-slate-400" : "text-slate-600 group-hover:text-slate-500",
                  )}
                >
                  {item.description}
                </span>
              </span>
            </button>
          );
        })}
      </nav>

      <div className="border-t border-white/10 p-3">
        <div className="flex items-center gap-3 rounded-lg px-2 py-2">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-blue-500/20 text-xs font-semibold text-blue-200">
            {initials(auth.user.display_name)}
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-slate-100">
              {auth.user.display_name}
            </p>
            <p className="truncate text-[11px] text-slate-500">{auth.user.email}</p>
          </div>
          <button
            type="button"
            onClick={onLogout}
            disabled={loggingOut}
            title="Sign out"
            aria-label="Sign out"
            className="rounded-md p-1.5 text-slate-400 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
          >
            <LogoutIcon className="h-4 w-4" />
          </button>
        </div>
        <div className="mt-1 flex items-center gap-1.5 px-2 pb-1 text-[10px] text-slate-600">
          <ShieldIcon className="h-3 w-3" />
          <span>
            {auth.role === "owner" || auth.role === "admin"
              ? "Write access enabled"
              : "Read-only workspace role"}
          </span>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#f4f6f8]">
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 lg:block">{sidebar}</aside>

      {mobileOpen ? (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true">
          <button
            type="button"
            className="absolute inset-0 bg-slate-950/50"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation overlay"
          />
          <aside className="absolute inset-y-0 left-0 w-64 max-w-[85vw] shadow-2xl">{sidebar}</aside>
        </div>
      ) : null}

      <div className="flex min-h-screen flex-col lg:pl-64">
        <header className="sticky top-0 z-20 border-b border-slate-200/80 bg-white/95 backdrop-blur">
          <div className="flex h-14 items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
            <div className="flex min-w-0 items-center gap-2.5">
              <button
                type="button"
                onClick={() => setMobileOpen(true)}
                className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 lg:hidden"
                aria-label="Open navigation"
              >
                <MenuIcon className="h-5 w-5" />
              </button>
              <div className="flex min-w-0 items-center gap-1.5 text-sm">
                <span className="hidden text-slate-400 sm:inline">Workspace</span>
                <span className="hidden text-slate-300 sm:inline">/</span>
                <span className="truncate font-medium text-slate-800">{activeItem.label}</span>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <div className="hidden items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-600 sm:flex">
                <span className="font-medium text-slate-800">{auth.organization.name}</span>
                <span className="text-slate-300">·</span>
                <span className="capitalize">{auth.role}</span>
              </div>
              <Button
                size="sm"
                variant="ghost"
                onClick={onLogout}
                disabled={loggingOut}
                className="sm:hidden"
                aria-label="Sign out"
              >
                <LogoutIcon className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-7">
          {children}
        </main>
      </div>
    </div>
  );
}
