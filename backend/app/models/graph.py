from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


NodeType = Literal[
    "campaign_claim",
    "organisation",
    "person",
    "payment_handle",
    "domain",
    "registry_record",
    "adverse_event",
]

NodeCategory = Literal["claimed", "verified", "warning", "high_risk", "unavailable", "missing", "not_applicable"]

EdgeRelation = Literal[
    "CLAIMS_ORG",
    "REQUESTS_PAYMENT",
    "PROMOTED_ON",
    "COLLECTS_VIA",
    "HAS_DOMAIN",
    "REGISTERED_AS",
    "COORDINATED_BY",
    "GOVERNED_BY",
    "PAYS_TO",
    "MATCHES_IDENTITY",
    "FLAGGED_IN",
]

EdgeStatus = Literal[
    "observed",
    "inferred",
    "not_found",
    "unavailable",
    "missing",
    "contradictory",
    "manual_review",
    "not_applicable",
]


class GraphNode(BaseModel):
    """Node inside the investigation evidence graph."""

    node_id: str
    type: NodeType
    label: str
    category: NodeCategory = "claimed"
    attributes: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    """Directed provenance edge inside the investigation MultiDiGraph."""

    edge_id: str
    source: str
    target: str
    relation: EdgeRelation
    status: EdgeStatus
    collector: str
    source_url: str | None = None
    excerpt: str | None = None
    retrieved_at: datetime
    match_method: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence_ids: list[str] = Field(default_factory=list)


class EvidenceGraphPayload(BaseModel):
    """React Flow and JSON-serializable graph representation."""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
