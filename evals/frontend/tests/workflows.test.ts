import assert from "node:assert/strict";
import test from "node:test";

import {
  allowedNextStatuses,
  excerpt,
  formatStatus,
  isTerminalJobStatus,
  jobStatusLabel,
} from "../lib/workflows";

test("incident status transitions mirror the backend lifecycle", () => {
  assert.deepEqual(allowedNextStatuses("new"), ["investigating", "needs_info", "closed"]);
  assert.deepEqual(allowedNextStatuses("investigating"), [
    "needs_info",
    "awaiting_approval",
    "resolved",
    "needs_attention",
    "closed",
  ]);
  assert.deepEqual(allowedNextStatuses("recovering"), ["resolved", "needs_attention"]);
  assert.deepEqual(allowedNextStatuses("resolved"), ["closed", "investigating"]);
  assert.deepEqual(allowedNextStatuses("closed"), []);
  assert.deepEqual(allowedNextStatuses("unknown"), []);
});

test("job status helpers distinguish active and terminal states", () => {
  assert.equal(isTerminalJobStatus("queued"), false);
  assert.equal(isTerminalJobStatus("running"), false);
  assert.equal(isTerminalJobStatus("succeeded"), true);
  assert.equal(isTerminalJobStatus("failed"), true);
  assert.equal(jobStatusLabel("queued"), "Queued");
  assert.equal(jobStatusLabel("running"), "Running");
  assert.equal(jobStatusLabel("succeeded"), "Completed");
  assert.equal(jobStatusLabel("failed"), "Failed");
});

test("display helpers format statuses and bound evidence excerpts", () => {
  assert.equal(formatStatus("needs_attention"), "needs attention");
  assert.equal(excerpt(null), null);
  assert.equal(excerpt("  short text  "), "short text");
  assert.equal(excerpt("x".repeat(20), 10), `${"x".repeat(9)}…`);
});
