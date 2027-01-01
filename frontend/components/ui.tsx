import type {
  ButtonHTMLAttributes,
  ReactNode,
} from "react";

import {
  AlertIcon,
  CheckCircleIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  InfoIcon,
} from "@/components/icons";
import type { JobStatus } from "@/lib/types";
import { formatStatus, jobStatusLabel } from "@/lib/workflows";

export function cn(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(" ");
}

export const inputClass =
  "mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm outline-none transition placeholder:text-slate-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500";

export const labelClass = "block text-sm font-medium text-slate-700";

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
type ButtonSize = "sm" | "md";

export function Button({
  variant = "secondary",
  size = "md",
  className,
  type = "button",
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: ButtonSize;
}) {
  const variants: Record<ButtonVariant, string> = {
    primary:
      "bg-blue-600 text-white shadow-sm hover:bg-blue-700 disabled:bg-blue-300",
    secondary:
      "border border-slate-300 bg-white text-slate-700 shadow-sm hover:bg-slate-50 disabled:text-slate-400",
    ghost: "text-slate-600 hover:bg-slate-100 hover:text-slate-900 disabled:text-slate-400",
    danger:
      "border border-red-200 bg-white text-red-700 shadow-sm hover:bg-red-50 disabled:text-red-300",
  };
  const sizes: Record<ButtonSize, string> = {
    sm: "gap-1.5 px-2.5 py-1.5 text-xs",
    md: "gap-2 px-3.5 py-2 text-sm",
  };
  return (
    <button
      type={type}
      className={cn(
        "inline-flex items-center justify-center rounded-lg font-medium transition disabled:cursor-not-allowed disabled:opacity-70",
        variants[variant],
        sizes[size],
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

export function Card({
  children,
  className,
  padding = "p-5",
}: {
  children: ReactNode;
  className?: string;
  padding?: string;
}) {
  return (
    <div className={cn("rounded-xl border border-slate-200/80 bg-white shadow-sm", padding, className)}>
      {children}
    </div>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        {eyebrow ? (
          <p className="text-xs font-semibold uppercase tracking-[0.14em] text-blue-600">
            {eyebrow}
          </p>
        ) : null}
        <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
        {description ? (
          <p className="mt-1.5 max-w-3xl text-sm leading-6 text-slate-600">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function SectionHeading({
  title,
  description,
  actions,
  count,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
  count?: number;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 className="text-base font-semibold text-slate-900">
          {title}
          {typeof count === "number" ? (
            <span className="ml-2 rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
              {count}
            </span>
          ) : null}
        </h2>
        {description ? <p className="mt-1 text-sm text-slate-600">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

const toneStyles: Record<string, string> = {
  slate: "border-slate-200 bg-slate-50 text-slate-700",
  blue: "border-blue-200 bg-blue-50 text-blue-700",
  green: "border-emerald-200 bg-emerald-50 text-emerald-700",
  amber: "border-amber-200 bg-amber-50 text-amber-800",
  orange: "border-orange-200 bg-orange-50 text-orange-800",
  red: "border-red-200 bg-red-50 text-red-700",
  purple: "border-purple-200 bg-purple-50 text-purple-700",
  indigo: "border-indigo-200 bg-indigo-50 text-indigo-700",
  teal: "border-teal-200 bg-teal-50 text-teal-700",
};

function toneForValue(value: string): string {
  switch (value) {
    case "ready":
    case "success":
    case "succeeded":
    case "resolved":
    case "approved":
    case "supported":
    case "active":
      return "green";
    case "new":
    case "queued":
      return "blue";
    case "investigating":
    case "running":
    case "needs_info":
    case "partially_supported":
    case "retry":
      return "amber";
    case "awaiting_approval":
    case "recovering":
      return "indigo";
    case "needs_attention":
    case "upstream_failed":
      return "orange";
    case "failed":
    case "rejected":
    case "critical":
    case "retrieval_failed":
    case "generation_failed":
      return "red";
    case "high":
      return "orange";
    case "medium":
      return "amber";
    case "low":
    case "skipped":
    case "inactive":
    case "closed":
      return "slate";
    case "insufficient_evidence":
      return "slate";
    default:
      return "purple";
  }
}

export function Badge({
  children,
  tone = "slate",
  dot = false,
  className,
}: {
  children: ReactNode;
  tone?: keyof typeof toneStyles;
  dot?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-semibold capitalize",
        toneStyles[tone] ?? toneStyles.slate,
        className,
      )}
    >
      {dot ? <span className="h-1.5 w-1.5 rounded-full bg-current opacity-80" /> : null}
      {children}
    </span>
  );
}

export function StatusBadge({ value, dot = false }: { value: string; dot?: boolean }) {
  return (
    <Badge tone={toneForValue(value)} dot={dot}>
      {formatStatus(value)}
    </Badge>
  );
}

export function JobBadge({ status }: { status: string }) {
  return (
    <Badge tone={toneForValue(status)} dot>
      {jobStatusLabel(status as JobStatus)}
    </Badge>
  );
}

export function ErrorAlert({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-2.5 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800",
        className,
      )}
    >
      <AlertIcon className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
}

export function NoticeBanner({
  children,
  className,
  tone = "success",
}: {
  children: ReactNode;
  className?: string;
  tone?: "success" | "info" | "warning";
}) {
  const styles = {
    success: "border-emerald-200 bg-emerald-50 text-emerald-800",
    info: "border-blue-200 bg-blue-50 text-blue-800",
    warning: "border-amber-200 bg-amber-50 text-amber-900",
  };
  const Icon = tone === "success" ? CheckCircleIcon : tone === "info" ? InfoIcon : AlertIcon;
  return (
    <div
      role="status"
      className={cn(
        "flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm",
        styles[tone],
        className,
      )}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0">{children}</div>
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  compact = false,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 bg-slate-50/60 px-5 text-center",
        compact ? "py-6" : "py-10",
      )}
    >
      {icon ? <div className="mb-2.5 text-slate-400">{icon}</div> : null}
      <p className="text-sm font-semibold text-slate-800">{title}</p>
      {description ? (
        <p className="mt-1 max-w-sm text-sm leading-5 text-slate-500">{description}</p>
      ) : null}
      {action ? <div className="mt-3">{action}</div> : null}
    </div>
  );
}

export function StatCard({
  label,
  value,
  hint,
  icon,
  tone = "slate",
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon?: ReactNode;
  tone?: "slate" | "blue" | "amber" | "red" | "green";
}) {
  const iconStyles = {
    slate: "bg-slate-100 text-slate-600",
    blue: "bg-blue-50 text-blue-600",
    amber: "bg-amber-50 text-amber-600",
    red: "bg-red-50 text-red-600",
    green: "bg-emerald-50 text-emerald-600",
  };
  return (
    <Card padding="p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">{value}</p>
          {hint ? <p className="mt-1 text-xs text-slate-500">{hint}</p> : null}
        </div>
        {icon ? (
          <div className={cn("rounded-lg p-2", iconStyles[tone])}>{icon}</div>
        ) : null}
      </div>
    </Card>
  );
}

export function Spinner({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <span
      className={cn(
        "inline-block animate-spin rounded-full border-2 border-current border-t-transparent",
        className,
      )}
      aria-hidden="true"
    />
  );
}

export function LoadingRows({ label = "Loading..." }: { label?: string }) {
  return (
    <div role="status" className="space-y-3 py-2">
      <p className="flex items-center gap-2 text-sm text-slate-500">
        <Spinner /> {label}
      </p>
      <div className="h-3 w-full animate-pulse rounded bg-slate-100" />
      <div className="h-3 w-5/6 animate-pulse rounded bg-slate-100" />
      <div className="h-3 w-2/3 animate-pulse rounded bg-slate-100" />
    </div>
  );
}

export function Pagination({
  total,
  limit,
  offset,
  loading,
  onChange,
}: {
  total: number;
  limit: number;
  offset: number;
  loading?: boolean;
  onChange: (nextOffset: number) => void;
}) {
  if (total <= limit) return null;
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(total, offset + limit);
  return (
    <div className="flex items-center justify-between gap-3 border-t border-slate-100 pt-3 text-xs text-slate-600">
      <span>
        {start}–{end} of {total}
      </span>
      <div className="flex items-center gap-1.5">
        <Button
          size="sm"
          disabled={offset === 0 || loading}
          onClick={() => onChange(Math.max(0, offset - limit))}
          aria-label="Previous page"
        >
          <ChevronLeftIcon className="h-3.5 w-3.5" />
          Previous
        </Button>
        <Button
          size="sm"
          disabled={offset + limit >= total || loading}
          onClick={() => onChange(offset + limit)}
          aria-label="Next page"
        >
          Next
          <ChevronRightIcon className="h-3.5 w-3.5" />
        </Button>
      </div>
    </div>
  );
}

export function ProgressBar({ value, tone = "blue" }: { value: number; tone?: "blue" | "amber" | "green" }) {
  const width = `${Math.max(0, Math.min(1, value)) * 100}%`;
  const colors = { blue: "bg-blue-500", amber: "bg-amber-500", green: "bg-emerald-500" };
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
      <div className={cn("h-full rounded-full", colors[tone])} style={{ width }} />
    </div>
  );
}
