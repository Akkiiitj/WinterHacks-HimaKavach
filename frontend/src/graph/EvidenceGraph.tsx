import { useMemo } from "react";
import {
  Background,
  Controls,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import type { GraphEdgeData, GraphNodeData } from "../types";

interface EvidenceGraphProps {
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  selectedEdgeId: string | null;
  onSelectEdge: (edge: GraphEdgeData | null) => void;
}

const NODE_STYLES: Record<GraphNodeData["category"], { bg: string; border: string; text: string }> = {
  claimed: { bg: "#fff3cc", border: "#d99200", text: "#231f1a" },
  verified: { bg: "#ecf7f1", border: "#1d6b48", text: "#231f1a" },
  warning: { bg: "#fff6e0", border: "#9a5b00", text: "#231f1a" },
  high_risk: { bg: "#fdf0ee", border: "#b42318", text: "#231f1a" },
  unavailable: { bg: "#f1ede6", border: "#9b9183", text: "#635c52" },
  missing: { bg: "#f1ede6", border: "#9b9183", text: "#635c52" },
  not_applicable: { bg: "#f1ede6", border: "#9b9183", text: "#635c52" },
};

const EDGE_COLORS: Record<GraphEdgeData["status"], string> = {
  observed: "#1d6b48",
  inferred: "#9a5b00",
  contradictory: "#b42318",
  manual_review: "#9a5b00",
  not_found: "#b8afa2",
  unavailable: "#b8afa2",
  missing: "#b8afa2",
  not_applicable: "#b8afa2",
};

const COLUMN_BY_TYPE: Record<GraphNodeData["type"], number> = {
  campaign_claim: 0,
  organisation: 1,
  payment_handle: 1,
  domain: 2,
  registry_record: 2,
  person: 2,
  adverse_event: 2,
};

export function EvidenceGraph({
  nodes,
  edges,
  selectedEdgeId,
  onSelectEdge,
}: EvidenceGraphProps) {
  const flowNodes: Node[] = useMemo(() => {
    const colCounts: Record<number, number> = { 0: 0, 1: 0, 2: 0 };
    return nodes.map((n) => {
      const col = COLUMN_BY_TYPE[n.type] ?? 1;
      const row = colCounts[col] ?? 0;
      colCounts[col] = row + 1;
      const palette = NODE_STYLES[n.category] ?? NODE_STYLES.claimed;
      return {
        id: n.node_id,
        position: { x: col * 380 + 30, y: row * 150 + 40 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        data: {
          label: (
            <div className="text-left">
              <div className="text-[10px] uppercase tracking-wider text-[#635c52] font-semibold">
                {n.type.replace("_", " ")}
              </div>
              <div className="text-xs font-bold leading-snug break-words text-[#231f1a]">
                {n.label}
              </div>
            </div>
          ),
        },
        style: {
          background: palette.bg,
          border: `1.5px solid ${palette.border}`,
          color: palette.text,
          borderRadius: "12px",
          padding: "8px 12px",
          width: 220,
          boxShadow: "0 4px 14px rgba(35, 31, 26, 0.06)",
        },
      };
    });
  }, [nodes]);

  const flowEdges: Edge[] = useMemo(() => {
    return edges.map((e) => {
      const isSelected = e.edge_id === selectedEdgeId;
      const color = EDGE_COLORS[e.status] ?? "#b8afa2";
      const dashed = e.status === "inferred" || e.status === "unavailable" || e.status === "missing";
      const activeColor = isSelected ? "#d99200" : color;
      return {
        id: e.edge_id,
        source: e.source,
        target: e.target,
        label: `${e.relation} [${e.edge_id}]`,
        animated: e.status === "contradictory" || isSelected,
        style: {
          stroke: activeColor,
          strokeWidth: isSelected ? 3.5 : e.status === "contradictory" ? 2.6 : 1.8,
          strokeDasharray: dashed ? "6 4" : undefined,
        },
        labelStyle: {
          fill: isSelected ? "#9a5b00" : "#231f1a",
          fontSize: 10,
          fontWeight: isSelected ? 700 : 600,
        },
        labelBgStyle: {
          fill: "#ffffff",
          fillOpacity: 0.94,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: activeColor,
        },
      };
    });
  }, [edges, selectedEdgeId]);

  return (
    <div className="h-[460px] w-full rounded-[18px] border border-[#e2e8f0] bg-[#f1f5f9] overflow-hidden winter-card-shadow">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        fitView
        onEdgeClick={(_, edge) => {
          const found = edges.find((item) => item.edge_id === edge.id) || null;
          onSelectEdge(found);
        }}
        onPaneClick={() => onSelectEdge(null)}
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#cbd5e1" gap={20} />
        <Controls />
      </ReactFlow>
    </div>
  );
}
