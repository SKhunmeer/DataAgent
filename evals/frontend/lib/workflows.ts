/** Shared UI rules that mirror backend workflow contracts. */

// Mirrors ALLOWED_TRANSITIONS in backend/app/services/incidents.py.
export const INCIDENT_STATUS_TRANSITIONS: Readonly<Record<string, readonly string[]>> = {
  new: ["investigating", "needs_info", "closed"],
  investigating: ["needs_info", "awaiting_approval", "resolved", "needs_attention", "closed"],
  needs_info: ["investigating", "closed"],
  awaiting_approval: ["approved", "rejected", "investigating"],
  approved: ["recovering", "rejected"],
  rejected: ["investigating", "closed"],
  recovering: ["resolved", "needs_attention"],
  needs_attention: ["investigating", "recovering", "closed"],
  resolved: ["closed", "investigating"],
  closed: [],
};

export function allowedNextStatuses(status: string): string[] {
  return [...(INCIDENT_STATUS_TRANSITIONS[status] ?? [])];
}

export function formatStatus(value: string): string {
  return value.replaceAll("_", " ");
}

export function isTerminalJobStatus(status: string): boolean {
  return status === "succeeded" || status === "failed";
}

export function jobStatusLabel(status: string): string {
  switch (status) {
    case "queued":
      return "Queued";
    case "running":
      return "Running";
    case "succeeded":
      return "Completed";
    case "failed":
      return "Failed";
    default:
      return formatStatus(status);
  }
}

export function excerpt(text: string | null | undefined, maxLength = 320): string | null {
  if (!text) return null;
  const normalized = text.trim();
  if (normalized.length <= maxLength) return normalized;
  return `${normalized.slice(0, maxLength - 1)}…`;
}
