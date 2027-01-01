import { readFile } from "node:fs/promises";
import path from "node:path";

import { NextResponse } from "next/server";

import { normalizeRagReport } from "@/lib/evaluation";

const REPORT_RELATIVE = "evals/reports/rag-v5-postgres-latency.json";
const DATASET_RELATIVE = "backend/app/rag/evaluation/datasets/v5/retrieval.json";

function candidateRoots(): string[] {
  const cwd = process.cwd();
  return [cwd, path.resolve(cwd, "..")];
}

async function readFirstExisting(relativePaths: string[], roots: string[]): Promise<string | null> {
  for (const root of roots) {
    for (const relativePath of relativePaths) {
      try {
        const target = path.isAbsolute(relativePath)
          ? relativePath
          : path.join(root, relativePath);
        return await readFile(target, "utf8");
      } catch {
        // Try the next candidate (different working directory or deployment layout).
      }
    }
  }
  return null;
}

export async function GET() {
  const roots = candidateRoots();
  const reportOverride = process.env.RAG_EVALUATION_REPORT_PATH;
  const datasetOverride = process.env.RAG_EVALUATION_DATASET_PATH;
  const reportCandidates = [
    ...(reportOverride ? [reportOverride] : []),
    REPORT_RELATIVE,
    path.join("..", REPORT_RELATIVE),
  ];
  const datasetCandidates = [
    ...(datasetOverride ? [datasetOverride] : []),
    DATASET_RELATIVE,
    path.join("..", DATASET_RELATIVE),
  ];

  const reportText = await readFirstExisting(reportCandidates, roots);
  if (reportText === null) {
    return NextResponse.json(
      {
        error: {
          code: "evaluation_report_missing",
          message:
            "No saved RAG evaluation report was found. Set RAG_EVALUATION_REPORT_PATH to a valid report JSON file.",
          details: {},
        },
      },
      { status: 404 },
    );
  }
  const datasetText = await readFirstExisting(datasetCandidates, roots);

  try {
    const parsedReport: unknown = JSON.parse(reportText);
    const parsedDataset: unknown = datasetText === null ? null : JSON.parse(datasetText);
    const normalized = normalizeRagReport(
      parsedReport,
      parsedDataset,
      reportOverride ?? REPORT_RELATIVE,
    );
    return NextResponse.json(normalized, {
      headers: { "cache-control": "no-store" },
    });
  } catch (caught) {
    const message = caught instanceof Error ? caught.message : "Invalid evaluation report.";
    return NextResponse.json(
      {
        error: {
          code: "evaluation_report_invalid",
          message: `Saved RAG evaluation data could not be read: ${message}`,
          details: {},
        },
      },
      { status: 500 },
    );
  }
}
