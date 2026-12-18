export type EvidenceStatus =
  | "observed"
  | "not_found"
  | "unavailable"
  | "missing"
  | "contradictory"
  | "manual_review"
  | "not_applicable";

export type RiskBand =
  | "lower_observed_risk"
  | "caution"
  | "high_risk"
  | "insufficient_evidence";

export type CoverageBand =
  | "insufficient_evidence"
  | "moderate_coverage"
  | "high_coverage";

export interface ParsedUpiClaim {
  input_type: "qr_image" | "upi_uri";
  raw_uri: string;
  pa: string;
  pn: string | null;
  mc: string | null;
  am: string | null;
  tn: string | null;
  supplied_campaign_url: string | null;
  user_observed_screen_text: string | null;
  parse_warnings: string[];
}

export interface CollectorOutcome {
  collector: string;
  status: EvidenceStatus;
  duration_ms: number;
  source_count: number;
  error: string | null;
}

export interface GraphNodeData {
  node_id: string;
  type:
    | "campaign_claim"
    | "organisation"
    | "person"
    | "payment_handle"
    | "domain"
    | "registry_record"
    | "adverse_event";
  label: string;
  category: "claimed" | "verified" | "warning" | "high_risk" | "unavailable" | "missing" | "not_applicable";
  attributes: Record<string, unknown>;
}

export interface GraphEdgeData {
  edge_id: string;
  source: string;
  target: string;
  relation: string;
  status:
    | "observed"
    | "inferred"
    | "not_found"
    | "unavailable"
    | "missing"
    | "contradictory"
    | "manual_review"
    | "not_applicable";
  collector: string;
  source_url: string | null;
  excerpt: string | null;
  retrieved_at: string;
  match_method: string | null;
  confidence: number;
  evidence_ids: string[];
}

export interface SignalAssessment {
  signal_key: string;
  label: string;
  weight: number;
  status: EvidenceStatus;
  risk_score: number | null;
  counts_toward_coverage: boolean;
  included_in_risk_denominator: boolean;
  reason: string;
  evidence_ids: string[];
}

export interface RiskAssessment {
  risk_score: number | null;
  risk_band: RiskBand;
  coverage_score: number;
  coverage_band: CoverageBand;
  hard_rule_triggered: string | null;
  manual_review_required: boolean;
  signals: SignalAssessment[];
  rules_version: string;
}

export interface ExplanationBullet {
  text: string;
  cited_edge_ids: string[];
}

export interface ExplanationResult {
  mode: "bedrock_validated" | "deterministic_fallback";
  validation_passed: boolean;
  validation_errors: string[];
  summary_banner: string;
  bullets: ExplanationBullet[];
  next_steps: string[];
  limitation_statement: string;
}

export interface InvestigationReport {
  investigation_id: string;
  created_at: string;
  schema_version: string;
  rules_version: string;
  claim: ParsedUpiClaim;
  collector_outcomes: CollectorOutcome[];
  graph: {
    nodes: GraphNodeData[];
    edges: GraphEdgeData[];
  };
  risk: RiskAssessment;
  explanation: ExplanationResult;
  metadata: Record<string, unknown>;
}
