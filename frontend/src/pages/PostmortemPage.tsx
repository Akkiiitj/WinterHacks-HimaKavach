import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AlertTriangle, ArrowLeft, CheckCircle2, ChevronDown, ExternalLink, Loader2, Play, ShieldAlert } from "lucide-react";
import { getInvestigation } from "../api/client";
import { ProvenanceDrawer } from "../components/ProvenanceDrawer";
import { RiskMeters } from "../components/RiskMeters";
import { EvidenceGraph } from "../graph/EvidenceGraph";
import type { GraphEdgeData, InvestigationReport } from "../types";

const STATUS_BADGE: Record<string, string> = {
  observed: "bg-[#ecf7f1] text-[#1d6b48]", not_found: "bg-[#f1ede6] text-[#635c52]",
  unavailable: "bg-[#f1ede6] text-[#635c52]", missing: "bg-[#f1ede6] text-[#635c52]",
  not_applicable: "bg-[#f1ede6] text-[#635c52]", contradictory: "bg-[#fdf0ee] text-[#b42318]",
  manual_review: "bg-[#fff6e0] text-[#9a5b00]", inferred: "bg-[#fff6e0] text-[#9a5b00]",
};
interface Props { cachedReport: InvestigationReport | null; onReportLoaded: (report: InvestigationReport) => void; }

export function PostmortemPage({ cachedReport, onReportLoaded }: Props) {
  const { id } = useParams<{ id: string }>(); const [searchParams] = useSearchParams();
  const location = useLocation(); const navigate = useNavigate();
  const initial = cachedReport?.investigation_id === id ? cachedReport : null;
  const [report, setReport] = useState<InvestigationReport | null>(initial);
  const [loading, setLoading] = useState(!initial); const [error, setError] = useState<string | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<GraphEdgeData | null>(null);
  const [view, setView] = useState<"graph" | "list">("graph"); const [playing, setPlaying] = useState(false);
  const [openSignals, setOpenSignals] = useState(false); const [openTechnical, setOpenTechnical] = useState(false);
  const explorerRef = useRef<HTMLElement>(null); const timerRef = useRef<number | null>(null);
  const requestedEdge = searchParams.get("edge") || (location.state as { highlightEdgeId?: string | null } | null)?.highlightEdgeId || null;

  useEffect(() => {
    if (!id) { setError("Missing investigation ID."); setLoading(false); return; }
    if (cachedReport?.investigation_id === id) { setReport(cachedReport); setLoading(false); setError(null); return; }
    let cancelled = false; setLoading(true); setError(null);
    getInvestigation(id).then((r) => { if (!cancelled) { setReport(r); onReportLoaded(r); } })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load investigation."); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [id, cachedReport, onReportLoaded]);

  useEffect(() => {
    if (!report) return;
    setSelectedEdge(report.graph.edges.find((e) => e.edge_id === requestedEdge) || report.graph.edges[0] || null);
  }, [report, requestedEdge]);
  useEffect(() => () => { if (timerRef.current !== null) window.clearTimeout(timerRef.current); }, []);

  const cards = useMemo(() => {
    if (!report) return [];
    const edges = report.graph.edges;
    const by = (...terms: string[]) => edges.find((e) => terms.some((term) => `${e.edge_id} ${e.relation} ${e.collector} ${e.excerpt || ""}`.toLowerCase().includes(term)));
    const org = by("claims_org", "identity", "registry", "darpan", "public_reg");
    const handle = by("e_105", "payment handle", "vpa", "upi");
    const website = by("domain", "tls", "web_crosslink", "campaign");
    const adverse = by("adverse", "e_106", "media");
    const domainNode = report.graph.nodes.find((n) => n.type === "domain");
    const domainAttrs = domainNode?.attributes || {};
    const domainAge = typeof domainAttrs.domain_age_days === "number" ? `${domainAttrs.domain_age_days.toLocaleString()} days (~${(domainAttrs.domain_age_days / 365.25).toFixed(0)} yrs)` : "age unavailable";
    const domainChecks = domainNode ? `${domainAge}; TLS ${domainAttrs.tls_valid === true ? "valid" : domainAttrs.tls_valid === false ? "not valid / unavailable" : "unavailable"}; MX ${domainAttrs.has_mx ? "yes" : "no"}/SPF ${domainAttrs.has_spf ? "yes" : "no"}; HTTP ${domainAttrs.http_status ?? "unavailable"}.` : "No candidate website/domain was available for these checks.";
    return [
      { title: "Organisation Identity", edge: org, text: org?.excerpt || "The QR provides a claimed recipient name; public registry and identity evidence is shown in the proof links." },
      { title: "Payment Handle Match", edge: handle, text: handle?.excerpt || `The payment handle is ${report.claim.pa}; a handle match is not bank account verification.` },
      { title: "Website Checks", edge: website, text: domainNode ? `${domainNode.label}: ${domainChecks} ${website?.excerpt || ""}` : domainChecks },
      { title: "Bank Account Verification", edge: null, text: "Unavailable in V1 (QR name is never treated as bank KYC)" },
      { title: "Adverse Media", edge: adverse, text: adverse?.excerpt || "No reports found does not guarantee safety. Review the recorded search evidence and its limits." },
    ];
  }, [report]);

  const selectAndScroll = (edge: GraphEdgeData | null | undefined) => {
    if (edge) setSelectedEdge(edge);
    explorerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const playPath = () => {
    if (!report) return;
    const path = ["e_101", "e_102", "e_104", "e_105"].map((eid) => report.graph.edges.find((e) => e.edge_id === eid)).filter((e): e is GraphEdgeData => !!e);
    if (!path.length) return;
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    setPlaying(true); selectAndScroll(path[0]); let i = 0;
    const advance = () => { i += 1; if (i >= path.length) { setPlaying(false); timerRef.current = null; return; } setSelectedEdge(path[i]); timerRef.current = window.setTimeout(advance, 1500); };
    timerRef.current = window.setTimeout(advance, 1500);
  };

  return <div className="space-y-6">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <button type="button" onClick={() => navigate("/")} className="inline-flex items-center gap-2 rounded-[12px] border border-[#e2e8f0] bg-white px-4 py-2 text-xs font-bold text-[#231f1a] hover:bg-[#fff3cc] transition winter-card-shadow"><ArrowLeft className="h-4 w-4 text-[#1d4d3e]" />Back to Simple Check</button>
      {report && <span className="text-xs font-mono font-medium text-[#635c52]">Evidence &amp; Transparency • {report.investigation_id}</span>}
    </div>
    {loading && <div className="rounded-[18px] border border-[#e8e1d5] bg-white p-8 flex items-center justify-center gap-2.5 text-sm winter-card-shadow"><Loader2 className="h-4 w-4 animate-spin text-[#9a5b00]" />Loading investigation evidence...</div>}
    {error && !loading && <div className="rounded-[18px] border border-[#f3c9c3] bg-[#fdf0ee] p-4 text-sm text-[#b42318] flex items-center gap-2.5"><AlertTriangle className="h-4 w-4" />{error}</div>}
    {report && !loading && <div className="space-y-6">
      <section className="rounded-[18px] border border-[#e2e8f0] bg-white p-5 winter-card-shadow space-y-5">
        <h2 className="text-lg font-bold text-[#231f1a]">At a Glance</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {[["Recipient (claimed, not bank-verified)", report.claim.pn || "Not provided in QR"], ["UPI ID", report.claim.pa], ["Amount", report.claim.am ? `₹${report.claim.am}` : "Not specified"], ["Payment Note", report.claim.tn || "Not provided"], ["Investigation ID", report.investigation_id]].map(([label, value]) => <div key={label} className="rounded-xl border border-[#e8e1d5] bg-[#faf9f6] p-3"><div className="text-[11px] font-medium text-[#635c52]">{label}</div><div className="mt-1 text-sm font-semibold text-[#231f1a] break-words">{value}</div></div>)}
        </div>
        <RiskMeters risk={report.risk} />
        <p className="text-xs text-[#635c52]">This is a public-evidence risk indicator, not a percentage chance of fraud. Bank-registered recipient verification is unavailable in V1.</p>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-bold text-[#231f1a]">What We Found</h2>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {cards.map((card) => <button key={card.title} type="button" onClick={() => selectAndScroll(card.edge)} className="text-left rounded-[16px] border border-[#e2e8f0] bg-white p-4 hover:border-[#d99200] hover:shadow-md transition winter-card-shadow">
            <div className="flex items-start gap-2"><span className={`mt-1 h-2.5 w-2.5 rounded-full shrink-0 ${!card.edge ? "bg-[#b8afa2]" : card.edge.status === "observed" ? "bg-[#1d6b48]" : card.edge.status === "contradictory" ? "bg-[#b42318]" : card.edge.status === "unavailable" || card.edge.status === "missing" ? "bg-[#b8afa2]" : "bg-[#d99200]"}`} /><div className="min-w-0 flex-1"><div className="font-bold text-sm text-[#231f1a]">{card.title}</div><p className="mt-1 text-xs leading-relaxed text-[#635c52]">{card.text}</p></div></div>
            {card.edge && <span onClick={(ev) => { ev.stopPropagation(); selectAndScroll(card.edge); }} className="inline-flex mt-2 rounded-full bg-[#fff3cc] px-2 py-0.5 font-mono text-[10px] font-semibold text-[#231f1a]">[{card.edge.edge_id}]</span>}
            <div className="mt-3 border-t border-[#f1ede6] pt-2 text-[10px] font-semibold text-[#8a6500]">Tap to inspect proof →</div>
          </button>)}
        </div>
      </section>

      <section ref={explorerRef} className="scroll-mt-5 space-y-3">
        <div className="rounded-xl border border-[#f0dcaa] bg-[#fff3cc] px-4 py-3 text-xs font-semibold text-[#5f4800]">Tip: Click any colored line or box below to read the exact source.</div>
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start">
          <div className="lg:col-span-2 rounded-[18px] border border-[#e2e8f0] bg-white p-4 space-y-3 winter-card-shadow">
            <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-base font-bold text-[#231f1a]">Evidence Explorer</h2><div className="inline-flex rounded-lg border border-[#e2e8f0] p-0.5"><button onClick={() => setView("graph")} className={`rounded-md px-3 py-1.5 text-xs font-semibold ${view === "graph" ? "bg-[#1d4d3e] text-white" : "text-[#635c52]"}`}>Visual Graph</button><button onClick={() => setView("list")} className={`rounded-md px-3 py-1.5 text-xs font-semibold ${view === "list" ? "bg-[#1d4d3e] text-white" : "text-[#635c52]"}`}>List View</button></div></div>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10px] font-medium text-[#635c52]"><span><i className="mr-1 inline-block h-2 w-2 rounded-full bg-[#1d6b48]"/>Green: Observed</span><span><i className="mr-1 inline-block h-2 w-2 rounded-full bg-[#d99200]"/>Amber: Inferred</span><span><i className="mr-1 inline-block h-2 w-2 rounded-full bg-[#b42318]"/>Red: Contradictory</span><span><i className="mr-1 inline-block h-2 w-2 rounded-full bg-[#b8afa2]"/>Grey: Unavailable</span></div>
            <button type="button" onClick={playPath} disabled={playing} className="inline-flex items-center gap-2 rounded-lg bg-[#1d4d3e] px-3.5 py-2 text-xs font-bold text-white hover:bg-[#163c30] disabled:opacity-70"><Play className="h-3.5 w-3.5" />{playing ? "Playing evidence path…" : "Play Step-by-Step"}</button>
            {view === "graph" ? <EvidenceGraph nodes={report.graph.nodes} edges={report.graph.edges} selectedEdgeId={selectedEdge?.edge_id || null} onSelectEdge={setSelectedEdge} /> : <div className="max-h-[460px] overflow-auto space-y-2">{report.graph.edges.map((edge) => { const from = report.graph.nodes.find((n) => n.node_id === edge.source)?.label || edge.source; const to = report.graph.nodes.find((n) => n.node_id === edge.target)?.label || edge.target; return <button key={edge.edge_id} onClick={() => setSelectedEdge(edge)} className={`w-full rounded-xl border p-3 text-left ${selectedEdge?.edge_id === edge.edge_id ? "border-[#d99200] bg-[#fffaf0]" : "border-[#e8e1d5] bg-[#faf9f6]"}`}><div className="flex flex-wrap items-center gap-2 text-xs"><span className="font-semibold">{from}</span><span className="text-[#635c52]">→ {edge.relation} →</span><span className="font-semibold">{to}</span><span className={`rounded-full px-2 py-0.5 text-[9px] font-bold uppercase ${STATUS_BADGE[edge.status] || STATUS_BADGE.missing}`}>{edge.status}</span></div><p className="mt-1.5 text-[11px] text-[#635c52]">{edge.excerpt || "No excerpt recorded."}</p><div className="mt-1 flex items-center justify-between gap-2 text-[10px] text-[#1d4d3e]"><span className="font-mono">{edge.edge_id} · {edge.collector}</span>{edge.source_url && <a onClick={(ev) => ev.stopPropagation()} href={edge.source_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 break-all hover:underline"><ExternalLink className="h-3 w-3 shrink-0" />{edge.source_url}</a>}</div></button>; })}</div>}
          </div>
          <div className="space-y-4"><ProvenanceDrawer edge={selectedEdge} onClose={() => setSelectedEdge(null)} />
            <div className="rounded-[18px] border border-[#e2e8f0] bg-white p-4 space-y-3 winter-card-shadow"><div className="flex items-center justify-between gap-2"><h3 className="text-xs font-bold uppercase tracking-wide">Grounded Audit Summary</h3><span className="rounded-full bg-[#f1ede6] px-2.5 py-0.5 text-[10px] font-mono">{report.explanation.mode}</span></div><div className="text-xs font-bold">{report.explanation.summary_banner}</div><ul className="space-y-2 text-xs">{report.explanation.bullets.map((b, i) => <li key={i} className="rounded-xl border border-[#e2e8f0] bg-[#f8fafc] p-2.5 leading-relaxed">{b.text} <span className="inline-flex flex-wrap gap-1 mt-1">{b.cited_edge_ids.map((eid) => <button key={eid} onClick={() => selectAndScroll(report.graph.edges.find((e) => e.edge_id === eid) || null)} className="rounded-full bg-[#fff3cc] px-2 py-0.5 font-mono text-[10px] font-semibold hover:bg-[#f4b41a]">[{eid}] <span className="font-sans">Tap to inspect proof →</span></button>)}</span></li>)}</ul><div className="border-t border-[#e8e1d5] pt-2.5"><div className="text-[11px] font-bold mb-1">Recommended Next Steps</div><ul className="space-y-1 text-[11px] text-[#635c52] list-disc pl-4">{report.explanation.next_steps.map((s, i) => <li key={i}>{s}</li>)}</ul></div></div>
          </div>
        </div>
      </section>

      <section className="overflow-hidden rounded-[18px] border border-[#e2e8f0] bg-white winter-card-shadow">
        <button type="button" onClick={() => setOpenSignals(!openSignals)} className="flex w-full items-center justify-between gap-3 px-4 py-4 text-left text-sm font-bold"><span>How was this score calculated? (View all {report.risk.signals.length} signals) ▾</span><ChevronDown className={`h-4 w-4 transition ${openSignals ? "rotate-180" : ""}`} /></button>
        {openSignals && <div><p className="px-4 pb-3 text-xs text-[#635c52]"><strong>Weight</strong> is how much a signal matters (totals 1.00). <strong>Sub-risk</strong> runs from 0.00 (no warning) to 1.00 (strong warning). Unavailable signals are never treated as safe or risky.</p><div className="px-4 pb-2 text-xs font-bold">Signal Breakdown (Rules {report.rules_version})</div><div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead className="bg-[#f1f5f9] text-[#635c52] uppercase text-[11px] font-bold"><tr>{["Signal", "Weight", "Status", "Sub-Risk", "Deterministic Reason"].map((h) => <th key={h} className="px-4 py-2.5">{h}</th>)}</tr></thead><tbody className="divide-y divide-[#e2e8f0]">{report.risk.signals.map((sig) => <tr key={sig.signal_key} className="hover:bg-[#f8fafc]"><td className="px-4 py-2.5 font-semibold">{sig.label}</td><td className="px-4 py-2.5 font-mono">{sig.weight.toFixed(2)}</td><td className="px-4 py-2.5"><span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${STATUS_BADGE[sig.status] || STATUS_BADGE.missing}`}>{sig.status}</span></td><td className="px-4 py-2.5 font-mono font-semibold">{sig.risk_score !== null ? sig.risk_score.toFixed(2) : "—"}</td><td className="px-4 py-2.5">{sig.reason}</td></tr>)}</tbody></table></div></div>}
      </section>

      <section className="overflow-hidden rounded-[18px] border border-[#e2e8f0] bg-white winter-card-shadow">
        <button type="button" onClick={() => setOpenTechnical(!openTechnical)} className="flex w-full items-center justify-between gap-3 px-4 py-4 text-left text-sm font-bold"><span>Technical collection log &amp; source references ▾</span><ChevronDown className={`h-4 w-4 transition ${openTechnical ? "rotate-180" : ""}`} /></button>
        {openTechnical && <div className="space-y-5 border-t border-[#e2e8f0] p-4">
          <div><h3 className="mb-2 text-xs font-bold">Collector latency &amp; status</h3><div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">{report.collector_outcomes.map((o) => <div key={o.collector} className="rounded-xl border border-[#e2e8f0] bg-[#faf9f6] p-3 text-xs"><div className="font-mono font-semibold truncate">{o.collector}</div><div className="mt-1 flex justify-between gap-1 text-[10px] text-[#635c52]"><span>{o.duration_ms.toFixed(0)} ms</span><span>{o.status}</span></div><div className="mt-1 text-[10px] text-[#635c52]">{o.source_count} sources{o.error ? ` · ${o.error}` : ""}</div></div>)}</div></div>
          <div><h3 className="mb-2 text-xs font-bold">Source URLs</h3><div className="space-y-1">{Array.from(new Set(report.graph.edges.map((e) => e.source_url).filter((u): u is string => !!u))).map((url) => <a key={url} href={url} target="_blank" rel="noopener noreferrer" className="block break-all text-[11px] text-[#1d4d3e] hover:underline">{url}</a>)}{!report.graph.edges.some((e) => e.source_url) && <p className="text-xs text-[#635c52]">No source URLs were recorded.</p>}</div></div>
          <div><h3 className="mb-2 text-xs font-bold">Evidence and cache timestamps</h3><div className="max-h-52 overflow-auto space-y-1">{report.graph.edges.map((e) => <div key={e.edge_id} className="text-[11px] text-[#635c52]"><span className="font-mono">{e.edge_id}</span> · {e.collector} · {new Date(e.retrieved_at).toLocaleString()}</div>)}</div></div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs"><div className="rounded-lg bg-[#faf9f6] p-3"><strong>Rules version:</strong> {report.rules_version}</div><div className="rounded-lg bg-[#faf9f6] p-3"><strong>Investigation ID:</strong> <span className="font-mono">{report.investigation_id}</span></div><div className="rounded-lg bg-[#faf9f6] p-3"><strong>Created:</strong> {new Date(report.created_at).toLocaleString()}</div><div className="rounded-lg bg-[#faf9f6] p-3"><strong>Schema version:</strong> {report.schema_version}</div></div>
          <footer className="rounded-xl border border-[#e2e8f0] bg-[#faf9f6] p-4 text-xs text-[#635c52] flex items-start gap-2.5">{report.risk.risk_band === "high_risk" ? <ShieldAlert className="h-4 w-4 text-[#b42318] shrink-0" /> : <CheckCircle2 className="h-4 w-4 text-[#1d6b48] shrink-0" />}<span>{report.explanation.limitation_statement}</span></footer>
          <details><summary className="cursor-pointer text-xs font-semibold">Raw report metadata</summary><pre className="mt-2 max-h-64 overflow-auto rounded-lg bg-[#f8fafc] p-3 text-[10px]">{JSON.stringify(report.metadata, null, 2)}</pre></details>
        </div>}
      </section>
    </div>}
  </div>;
}
