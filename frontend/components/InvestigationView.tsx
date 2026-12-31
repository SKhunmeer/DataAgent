import type { InvestigationResult } from "@/lib/types";

const groundingStyles: Record<string, string> = {
  supported: "bg-green-100 text-green-800",
  partially_supported: "bg-amber-100 text-amber-800",
  insufficient_evidence: "bg-zinc-200 text-zinc-800",
  retrieval_failed: "bg-orange-100 text-orange-800",
  generation_failed: "bg-red-100 text-red-800",
};

export function InvestigationView({ result }: { result: InvestigationResult }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
            groundingStyles[result.grounding_status] ?? "bg-zinc-200 text-zinc-800"
          }`}
        >
          {result.grounding_status.replaceAll("_", " ")}
        </span>
        <span className="rounded-full bg-zinc-100 px-2.5 py-1 text-xs text-zinc-700">
          {result.execution_status}
        </span>
        {result.abstained ? (
          <span className="rounded-full bg-zinc-100 px-2.5 py-1 text-xs text-zinc-700">
            abstained
          </span>
        ) : null}
        <span className="text-xs text-zinc-500">
          model: {result.model_name}
          {result.error_category ? ` · error: ${result.error_category}` : ""}
        </span>
      </div>

      {result.investigation_summary ? (
        <p className="text-sm leading-6 text-zinc-800">{result.investigation_summary}</p>
      ) : null}
      {result.abstention_reason ? (
        <p className="rounded-md bg-zinc-50 px-3 py-2 text-sm text-zinc-700">
          Abstention reason: {result.abstention_reason}
        </p>
      ) : null}

      {result.ranked_root_causes.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-zinc-900">Ranked root causes</h4>
          <ul className="mt-2 space-y-2">
            {result.ranked_root_causes.map((cause) => (
              <li key={cause.root_cause_id} className="rounded-md border border-zinc-200 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-medium text-zinc-900">
                    {cause.rank}. {cause.root_cause_label}{" "}
                    <span className="font-mono text-xs text-zinc-500">
                      ({cause.root_cause_id})
                    </span>
                  </p>
                  <span className="text-xs text-zinc-600">
                    confidence: {(cause.confidence * 100).toFixed(0)}%
                  </span>
                </div>
                <p className="mt-1 text-sm text-zinc-700">{cause.explanation}</p>
                {cause.missing_information.length > 0 ? (
                  <p className="mt-1 text-xs text-zinc-500">
                    Missing information: {cause.missing_information.join("; ")}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2">
        <div className="rounded-md border border-zinc-200 p-3">
          <h4 className="text-sm font-semibold text-zinc-900">Localization</h4>
          <p className="mt-1 text-sm text-zinc-700">
            {result.localization.component_type && result.localization.component_id
              ? `${result.localization.component_type}: ${result.localization.component_id} (${result.localization.status})`
              : result.localization.status}
          </p>
          {result.localization.explanation ? (
            <p className="mt-1 text-xs text-zinc-500">{result.localization.explanation}</p>
          ) : null}
        </div>
        <div className="rounded-md border border-zinc-200 p-3">
          <h4 className="text-sm font-semibold text-zinc-900">Downstream impact</h4>
          <p className="mt-1 text-sm text-zinc-700">{result.downstream_impact.status}</p>
          {result.downstream_impact.affected_targets.length > 0 ? (
            <p className="mt-1 text-xs text-zinc-500">
              Targets: {result.downstream_impact.affected_targets.join(", ")}
            </p>
          ) : null}
        </div>
      </div>

      {result.evidence_claims.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-zinc-900">Evidence claims</h4>
          <ul className="mt-2 space-y-2">
            {result.evidence_claims.map((claim) => (
              <li key={claim.claim_id} className="rounded-md bg-zinc-50 p-3 text-sm">
                <p className="text-zinc-800">
                  <span className="font-mono text-xs text-zinc-600">{claim.root_cause_id}</span> ·{" "}
                  {claim.relationship}: {claim.reasoning}
                </p>
                <p className="mt-1 break-all font-mono text-xs text-zinc-500">
                  cites: {claim.cited_evidence_ids.join(", ")}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {result.retrieved_knowledge.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-zinc-900">
            Retrieved historical knowledge
          </h4>
          <ul className="mt-2 space-y-1">
            {result.retrieved_knowledge.map((citation) => (
              <li key={`${citation.evidence_id}-${citation.final_rank}`} className="text-sm">
                <span className="font-medium text-zinc-800">{citation.title}</span>{" "}
                <span className="text-xs text-zinc-500">
                  (v{citation.document_version}, {citation.retrieval_method}, rank{" "}
                  {citation.final_rank})
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {result.limitations.length > 0 ? (
        <div>
          <h4 className="text-sm font-semibold text-zinc-900">Limitations</h4>
          <ul className="mt-1 list-disc pl-5 text-sm text-zinc-600">
            {result.limitations.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
