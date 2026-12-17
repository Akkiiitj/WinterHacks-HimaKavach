import { ExternalLink, X } from "lucide-react";
import type { GraphEdgeData } from "../types";

interface ProvenanceDrawerProps {
  edge: GraphEdgeData | null;
  onClose: () => void;
}

export function ProvenanceDrawer({ edge, onClose }: ProvenanceDrawerProps) {
  if (!edge) {
    return (
      <div className="rounded-[18px] border border-[#e2e8f0] bg-[#ffffff] p-4 text-xs text-[#635c52] winter-card-shadow leading-relaxed">
        Click any edge on the graph or any{" "}
        <code className="rounded bg-[#fff3cc] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[#231f1a]">
          [e_xxx]
        </code>{" "}
        citation chip to inspect its collector provenance, excerpt, and source URL.
      </div>
    );
  }

  return (
    <div className="rounded-[18px] border border-[#e2e8f0] border-l-4 border-l-[#f4b41a] bg-[#ffffff] p-4 space-y-3 winter-card-shadow">
      <div className="flex items-start justify-between gap-2">
        <div>
          <span className="inline-block rounded-full bg-[#fff3cc] px-2.5 py-0.5 text-[11px] font-mono font-semibold text-[#231f1a]">
            {edge.edge_id}
          </span>
          <h3 className="mt-1.5 text-sm font-bold text-[#231f1a]">{edge.relation}</h3>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-full p-1 text-[#635c52] hover:bg-[#faf7f2] hover:text-[#231f1a] transition"
          aria-label="Close provenance drawer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="grid grid-cols-2 gap-2 text-xs">
        <div className="rounded-[12px] border border-[#e2e8f0] bg-[#f8fafc] p-2.5">
          <div className="text-[#635c52] font-medium">Status</div>
          <div className="font-bold uppercase text-[#231f1a] mt-0.5">{edge.status}</div>
        </div>
        <div className="rounded-[12px] border border-[#e2e8f0] bg-[#f8fafc] p-2.5">
          <div className="text-[#635c52] font-medium">Collector</div>
          <div className="font-mono font-semibold text-[#231f1a] mt-0.5 truncate" title={edge.collector}>
            {edge.collector}
          </div>
        </div>
        <div className="rounded-[12px] border border-[#e2e8f0] bg-[#f8fafc] p-2.5">
          <div className="text-[#635c52] font-medium">Confidence</div>
          <div className="font-bold text-[#231f1a] mt-0.5">{Math.round(edge.confidence * 100)}%</div>
        </div>
        <div className="rounded-[12px] border border-[#e2e8f0] bg-[#f8fafc] p-2.5">
          <div className="text-[#635c52] font-medium">Retrieved</div>
          <div className="text-[#231f1a] font-medium mt-0.5 truncate" title={edge.retrieved_at}>
            {new Date(edge.retrieved_at).toLocaleString()}
          </div>
        </div>
      </div>

      {edge.match_method && (
        <div className="text-xs text-[#231f1a]">
          <span className="text-[#635c52] font-medium">Match method: </span>
          <code className="rounded bg-[#fff6e0] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[#9a5b00]">
            {edge.match_method}
          </code>
        </div>
      )}

      <div className="rounded-[12px] border border-[#e2e8f0] bg-[#f8fafc] p-3 text-xs text-[#231f1a] leading-relaxed">
        <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-[#635c52]">
          Evidence Excerpt
        </div>
        {edge.excerpt || "No excerpt recorded."}
      </div>

      {edge.source_url && (
        <a
          href={edge.source_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#1d4d3e] hover:underline hover:text-[#9a5b00] break-all"
        >
          <ExternalLink className="h-3.5 w-3.5 shrink-0" />
          {edge.source_url}
        </a>
      )}
    </div>
  );
}
