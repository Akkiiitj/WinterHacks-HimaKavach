import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Loader2,
  ShieldAlert,
} from "lucide-react";
import { getInvestigation } from "../api/client";
import { ProvenanceDrawer } from "../components/ProvenanceDrawer";
import { RiskMeters } from "../components/RiskMeters";
import { EvidenceGraph } from "../graph/EvidenceGraph";
import type { GraphEdgeData, InvestigationReport } from "../types";

const STATUS_BADGE: Record<string, string> = {
  observed: "bg-[#ecf7f1] text-[#1d6b48]",
  not_found: "bg-[#f1ede6] text-[#635c52]",
  unavailable: "bg-[#f1ede6] text-[#635c52]",
  missing: "bg-[#f1ede6] text-[#635c52]",
  not_applicable: "bg-[#f1ede6] text-[#635c52]",
  contradictory: "bg-[#fdf0ee] text-[#b42318]",
  manual_review: "bg-[#fff6e0] text-[#9a5b00]",
};

interface PostmortemPageProps {
  cachedReport: InvestigationReport | null;
  onReportLoaded: (report: InvestigationReport) => void;
}

export function PostmortemPage({ cachedReport, onReportLoaded }: PostmortemPageProps) {
  const { id } = useParams<{ id: string }>();
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();

  const initialReport =
    cachedReport && id && cachedReport.investigation_id === id ? cachedReport : null;

  const [report, setReport] = useState<InvestigationReport | null>(initialReport);
  const [loading, setLoading] = useState(!initialReport);
  const [error, setError] = useState<string | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<GraphEdgeData | null>(null);

  const highlightEdgeId =
    searchParams.get("edge") ||
    (location.state as { highlightEdgeId?: string | null } | null)?.highlightEdgeId ||
    null;

  useEffect(() => {
    if (!id) {
      setError("Missing investigation ID.");
      setLoading(false);
      return;
    }

    if (cachedReport && cachedReport.investigation_id === id) {
      setReport(cachedReport);
      setLoading(false);
      setError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    getInvestigation(id)
      .then((fetched) => {
        if (cancelled) return;
        setReport(fetched);
        onReportLoaded(fetched);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Failed to load investigation.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [id, cachedReport, onReportLoaded]);

  useEffect(() => {
    if (!report || !highlightEdgeId) return;
    const found = report.graph.edges.find((e) => e.edge_id === highlightEdgeId) || null;
    if (found) {
      setSelectedEdge(found);
    }
  }, [report, highlightEdgeId]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={() => navigate("/")}
          className="inline-flex items-center gap-2 rounded-[12px] border border-[#e2e8f0] bg-[#ffffff] px-4 py-2 text-xs font-bold text-[#231f1a] hover:bg-[#fff3cc] transition winter-card-shadow"
        >
          <ArrowLeft className="h-4 w-4 text-[#1d4d3e]" />
          Back to Simple Summary
        </button>

        {report && (
          <span className="text-xs font-mono font-medium text-[#635c52]">
            Technical Postmortem • {report.investigation_id}
          </span>
        )}
      </div>

      {loading && (
        <div className="rounded-[18px] border border-[#e8e1d5] bg-[#ffffff] p-8 flex items-center justify-center gap-2.5 text-sm text-[#231f1a] winter-card-shadow">
          <Loader2 className="h-4 w-4 animate-spin text-[#9a5b00]" />
          Loading technical investigation report...
        </div>
      )}

      {error && !loading && (
        <div className="rounded-[18px] border border-[#f3c9c3] bg-[#fdf0ee] p-4 text-sm text-[#b42318] flex items-center gap-2.5">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {report && !loading && (
        <div className="space-y-6">
          {/* Parsed Claim Strip */}
          <section className="rounded-[18px] border border-[#e2e8f0] bg-[#ffffff] p-4 sm:p-5 flex flex-wrap gap-5 items-center justify-between text-xs winter-card-shadow">
            <div className="space-y-1">
              <div className="text-[#635c52] font-medium">Extracted Payment Handle (pa)</div>
              <div className="font-mono text-sm font-bold text-[#9a5b00]">{report.claim.pa}</div>
            </div>
            <div className="space-y-1">
              <div className="text-[#635c52] font-medium">QR Claimed Name (pn — unverified)</div>
              <div className="font-bold text-[#231f1a]">{report.claim.pn || "Not provided in QR"}</div>
            </div>
            {report.claim.am && (
              <div className="space-y-1">
                <div className="text-[#635c52] font-medium">Amount</div>
                <div className="font-mono font-semibold text-[#231f1a]">₹{report.claim.am}</div>
              </div>
            )}
            {report.claim.tn && (
              <div className="space-y-1">
                <div className="text-[#635c52] font-medium">Note (tn)</div>
                <div className="text-[#231f1a] font-medium">{report.claim.tn}</div>
              </div>
            )}
            <div className="space-y-1">
              <div className="text-[#635c52] font-medium">Investigation ID</div>
              <div className="font-mono text-[#635c52]">{report.investigation_id}</div>
            </div>
          </section>

          {/* Dual Meters */}
          <RiskMeters risk={report.risk} />

          {/* Collector Telemetry */}
          <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5">
            {report.collector_outcomes.map((o) => (
              <div
                key={o.collector}
                className="rounded-[14px] border border-[#e2e8f0] bg-[#ffffff] p-3 text-xs winter-card-shadow"
              >
                <div className="flex items-center justify-between gap-1.5">
                  <span className="font-mono font-semibold text-[#231f1a] truncate">{o.collector}</span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${STATUS_BADGE[o.status] || "bg-[#f1ede6] text-[#635c52]"}`}
                  >
                    {o.status}
                  </span>
                </div>
                <div className="mt-1.5 text-[11px] text-[#635c52] font-medium">
                  {o.duration_ms.toFixed(0)} ms
                </div>
              </div>
            ))}
          </section>

          {/* Interactive Graph + Provenance Drawer */}
          <section className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start">
            <div className="lg:col-span-2 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#635c52]">
                <span className="font-bold text-[#231f1a] text-sm">Interactive Evidence Graph</span>
                <span>Green: Observed • Amber: Inferred • Red: Contradictory • Grey: Missing/Unavailable</span>
              </div>
              <EvidenceGraph
                nodes={report.graph.nodes}
                edges={report.graph.edges}
                selectedEdgeId={selectedEdge?.edge_id || null}
                onSelectEdge={setSelectedEdge}
              />
            </div>

            <div className="space-y-4">
              <ProvenanceDrawer edge={selectedEdge} onClose={() => setSelectedEdge(null)} />

              {/* Validated Explanation */}
              <div className="rounded-[18px] border border-[#e2e8f0] bg-[#ffffff] p-4 space-y-3 winter-card-shadow">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase tracking-wide text-[#231f1a]">
                    Grounded Audit Summary
                  </h3>
                  <span className="rounded-full bg-[#f1ede6] px-2.5 py-0.5 text-[10px] font-mono font-medium text-[#635c52]">
                    {report.explanation.mode}
                  </span>
                </div>
                <div className="text-xs font-bold text-[#231f1a]">
                  {report.explanation.summary_banner}
                </div>
                <ul className="space-y-2 text-xs text-[#231f1a]">
                  {report.explanation.bullets.map((b, i) => (
                    <li
                      key={i}
                      className="rounded-[12px] border border-[#e2e8f0] bg-[#f8fafc] p-2.5 leading-relaxed"
                    >
                      <span>{b.text} </span>
                      <span className="inline-flex flex-wrap gap-1 mt-1">
                        {b.cited_edge_ids.map((eid) => (
                          <button
                            key={eid}
                            type="button"
                            onClick={() => {
                              const found = report.graph.edges.find((e) => e.edge_id === eid) || null;
                              setSelectedEdge(found);
                            }}
                            className="rounded-full bg-[#fff3cc] px-2 py-0.5 font-mono text-[10px] font-semibold text-[#231f1a] hover:bg-[#f4b41a] transition"
                          >
                            {eid}
                          </button>
                        ))}
                      </span>
                    </li>
                  ))}
                </ul>
                <div className="border-t border-[#e8e1d5] pt-2.5">
                  <div className="text-[11px] font-bold text-[#231f1a] mb-1">Recommended Next Steps</div>
                  <ul className="space-y-1 text-[11px] text-[#635c52] list-disc pl-4 leading-relaxed">
                    {report.explanation.next_steps.map((step, i) => (
                      <li key={i}>{step}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          </section>

          {/* Signal Score Table */}
          <section className="rounded-[18px] border border-[#e2e8f0] bg-[#ffffff] overflow-hidden winter-card-shadow">
            <div className="px-4 py-3 border-b border-[#e2e8f0] text-xs font-bold text-[#231f1a]">
              Signal Breakdown (Rules {report.rules_version})
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-[#f1f5f9] text-[#635c52] uppercase text-[11px] font-bold tracking-wide">
                  <tr>
                    <th className="px-4 py-2.5">Signal</th>
                    <th className="px-4 py-2.5">Weight</th>
                    <th className="px-4 py-2.5">Status</th>
                    <th className="px-4 py-2.5">Sub-Risk</th>
                    <th className="px-4 py-2.5">Deterministic Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#e2e8f0]">
                  {report.risk.signals.map((sig) => (
                    <tr key={sig.signal_key} className="hover:bg-[#f8fafc] transition">
                      <td className="px-4 py-2.5 font-semibold text-[#231f1a]">{sig.label}</td>
                      <td className="px-4 py-2.5 font-mono text-[#635c52]">{sig.weight.toFixed(2)}</td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${STATUS_BADGE[sig.status] || "bg-[#f1ede6] text-[#635c52]"}`}
                        >
                          {sig.status}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 font-mono font-semibold text-[#231f1a]">
                        {sig.risk_score !== null ? sig.risk_score.toFixed(2) : "—"}
                      </td>
                      <td className="px-4 py-2.5 text-[#231f1a]">{sig.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Permanent Limitation Statement */}
          <footer className="rounded-[18px] border border-[#e2e8f0] bg-[#ffffff] p-4 text-xs text-[#635c52] flex items-start gap-2.5 winter-card-shadow">
            {report.risk.risk_band === "high_risk" ? (
              <ShieldAlert className="h-4 w-4 text-[#b42318] shrink-0 mt-0.5" />
            ) : (
              <CheckCircle2 className="h-4 w-4 text-[#1d6b48] shrink-0 mt-0.5" />
            )}
            <span>{report.explanation.limitation_statement}</span>
          </footer>
        </div>
      )}
    </div>
  );
}
