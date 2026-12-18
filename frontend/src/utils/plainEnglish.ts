import type {
  GraphEdgeData,
  GraphNodeData,
  InvestigationReport,
  RiskAssessment,
  SignalAssessment,
} from "../types";

export type SimpleStatusColor = "green" | "amber" | "red";

export interface SimpleVerdictBanner {
  color: SimpleStatusColor;
  title: string;
  subtitle: string;
}

export interface SimpleChainCard {
  stepNumber: 1 | 2 | 3 | 4;
  stepTitle: string;
  status: SimpleStatusColor;
  mainValue: string;
  shortLabel: string;
  oneLineReason: string;
  sourceUrl: string | null;
  edgeId: string | null;
}

export interface PlainEnglishSummary {
  banner: SimpleVerdictBanner;
  cards: [SimpleChainCard, SimpleChainCard, SimpleChainCard, SimpleChainCard];
  actions: string[];
}

export function formatDaysToPlainAge(days: number): string {
  if (days >= 365) {
    const years = Math.floor(days / 365);
    return `~${years} ${years === 1 ? "year" : "years"} old`;
  }
  if (days >= 30) {
    const months = Math.floor(days / 30);
    return `~${months} ${months === 1 ? "month" : "months"} old`;
  }
  return `${days} ${days === 1 ? "day" : "days"} old`;
}

export function formatShortAge(days: number): string {
  if (days >= 365) {
    const years = Math.floor(days / 365);
    return `${years} ${years === 1 ? "yr" : "yrs"} old`;
  }
  if (days >= 30) {
    const months = Math.floor(days / 30);
    return `${months} ${months === 1 ? "mo" : "mos"} old`;
  }
  return `${days} ${days === 1 ? "day" : "days"} old`;
}

export function translateTechnicalText(raw: string): string {
  let out = raw.trim();

  // Convert "7127 days old" or "7127 days" into human-readable years/months
  out = out.replace(/(\d+)\s+days?\s+old/gi, (_, numStr) => {
    const days = Number(numStr);
    return Number.isFinite(days) ? formatDaysToPlainAge(days) : _;
  });
  out = out.replace(/\b(\d+)\s+days?\b/gi, (_, numStr) => {
    const days = Number(numStr);
    return Number.isFinite(days) ? formatDaysToPlainAge(days) : _;
  });

  const replacements: Array<[RegExp, string]> = [
    [/\bnot_found\b/gi, "Not listed publicly"],
    [/\bunavailable\b/gi, "Not checked in this version"],
    [/\bmanual_review\b/gi, "Needs a quick check"],
    [/\bcontradictory\b/gi, "Mismatch found"],
    [/\bobserved\b/gi, "Confirmed"],
    [/\bVPA\b/g, "UPI ID"],
    [/\bPSP Bank-KYC\b/gi, "bank owner check"],
    [/\bbank KYC\b/gi, "bank account name check"],
    [/\bTLS validation failed\b/gi, "security lock check failed"],
    [/\bvalid TLS\b/gi, "a valid security lock"],
    [/\bWHOIS age redacted\/unavailable\b/gi, "Website registration age is hidden"],
    [/\bWHOIS and TLS telemetry\b/gi, "website age and security details"],
    [/\bHR-\d+[_A-Z0-9]*\b/g, ""],
  ];

  for (const [pattern, replacement] of replacements) {
    out = out.replace(pattern, replacement);
  }

  return out.replace(/\s{2,}/g, " ").trim();
}

function getSignal(signals: SignalAssessment[], key: string): SignalAssessment | undefined {
  return signals.find((s) => s.signal_key === key);
}

function findEdgeByRelation(
  edges: GraphEdgeData[],
  relations: string[]
): GraphEdgeData | undefined {
  for (const rel of relations) {
    const found = edges.find((e) => e.relation === rel);
    if (found) return found;
  }
  return undefined;
}

function mapBanner(report: InvestigationReport): SimpleVerdictBanner {
  const { risk, claim } = report;
  const override = risk.hard_rule_triggered;
  const adverseSig = getSignal(risk.signals, "adverse_media");
  const domainNode = report.graph.nodes.find((n) => n.type === "domain");
  const ageDays =
    typeof domainNode?.attributes?.domain_age_days === "number"
      ? domainNode.attributes.domain_age_days
      : null;

  if (risk.risk_band === "lower_observed_risk") {
    return {
      color: "green",
      title: "Looks Safe — Verified Public Details",
      subtitle: `We found established public records for ${claim.pn || claim.pa}, and this UPI ID matches what we checked.`,
    };
  }

  if (risk.risk_band === "high_risk") {
    if (override === "HR-1_VERIFIED_DOMAIN_VPA_CONTRADICTION") {
      return {
        color: "red",
        title: "Warning — Payment ID Doesn't Match Website",
        subtitle:
          "The official website lists a different UPI ID than the one in this payment request. Do not send money until you verify directly.",
      };
    }
    if (adverseSig?.status === "observed" && (adverseSig.risk_score ?? 0) >= 0.8) {
      return {
        color: "red",
        title: "Warning — Fraud or Scam Report Found",
        subtitle:
          "A credible news report or official notice has flagged this name or UPI ID. Do not pay without confirming independently.",
      };
    }
    if (ageDays !== null && ageDays < 60) {
      return {
        color: "red",
        title: "Warning — Brand-New Website Cannot Be Verified",
        subtitle: `The linked website is only ${formatDaysToPlainAge(ageDays)} and has no independent verification yet.`,
      };
    }
    return {
      color: "red",
      title: "Warning — Strong Red Flags Found",
      subtitle:
        "Our checks found conflicting details or serious warning signs. Pause and confirm directly before donating.",
    };
  }

  if (risk.risk_band === "caution") {
    if (override === "HR-3_UNLINKED_PERSONAL_VPA_CAUTION") {
      return {
        color: "amber",
        title: "Check First — Personal-Style UPI ID",
        subtitle:
          "This UPI ID looks like a personal account and wasn't confirmed on an official website—double-check who receives it.",
      };
    }
    return {
      color: "amber",
      title: "Check First — Some Details Need Confirmation",
      subtitle:
        "We found some public details, but couldn't confirm every link between the charity, its website, and this UPI ID.",
    };
  }

  return {
    color: "amber",
    title: "Not Enough Info Found — Check Directly",
    subtitle:
      "Too few public records were available to verify this request, so please check directly with the organiser before paying.",
  };
}

function buildCard1PaymentRequest(report: InvestigationReport): SimpleChainCard {
  const { claim, risk, graph } = report;
  const pubSig = getSignal(risk.signals, "public_entity_linkage");
  const edge = findEdgeByRelation(graph.edges, [
    "MATCHES_IDENTITY",
    "CLAIMS_ORG",
    "REQUESTS_PAYMENT",
    "PAYS_TO",
  ]);
  const originLabel = claim.input_type === "qr_image" ? "From your QR" : "From your UPI link";

  if (pubSig?.status === "manual_review") {
    return {
      stepNumber: 1,
      stepTitle: "Payment Request",
      status: "amber",
      mainValue: claim.pa,
      shortLabel: "Check name on UPI app",
      oneLineReason:
        "The name you saw on your UPI app didn't clearly match the charity name—verify the recipient before paying.",
      sourceUrl: edge?.source_url || null,
      edgeId: edge?.edge_id || null,
    };
  }

  if (pubSig?.status === "observed" && (pubSig.risk_score ?? 1) <= 0.2) {
    return {
      stepNumber: 1,
      stepTitle: "Payment Request",
      status: "green",
      mainValue: claim.pa,
      shortLabel: originLabel,
      oneLineReason: claim.pn
        ? `Public listings match "${claim.pn}". Bank-account owner KYC isn't checked in this version, so confirm the name in your UPI app.`
        : "Payment ID extracted cleanly. Confirm the bank-registered recipient name inside your UPI app before paying.",
      sourceUrl: edge?.source_url || null,
      edgeId: edge?.edge_id || null,
    };
  }

  if (pubSig?.status === "unavailable" || pubSig?.status === "missing") {
    return {
      stepNumber: 1,
      stepTitle: "Payment Request",
      status: "amber",
      mainValue: claim.pa,
      shortLabel: "Could not verify bank name yet",
      oneLineReason:
        "We read this UPI ID from your input, but couldn't confirm the bank-registered owner name from public records.",
      sourceUrl: edge?.source_url || null,
      edgeId: edge?.edge_id || null,
    };
  }

  return {
    stepNumber: 1,
    stepTitle: "Payment Request",
    status: claim.pn ? "green" : "amber",
    mainValue: claim.pa,
    shortLabel: originLabel,
    oneLineReason: claim.pn
      ? `Payment request names "${claim.pn}". Always check the bank-registered name shown in your UPI app.`
      : "No organisation name was included in this payment link—confirm who owns this UPI ID before paying.",
    sourceUrl: edge?.source_url || null,
    edgeId: edge?.edge_id || null,
  };
}

function buildCard2WebsiteCheck(
  report: InvestigationReport,
  domainNode: GraphNodeData | undefined
): SimpleChainCard {
  const { risk, graph } = report;
  const webSig = getSignal(risk.signals, "web_domain");
  const govSig = getSignal(risk.signals, "governance");
  const edge = findEdgeByRelation(graph.edges, ["HAS_DOMAIN", "REGISTERED_AS"]);

  const domainName = domainNode?.label || null;
  const sourceUrl = edge?.source_url || (domainName ? `https://${domainName}` : null);
  const ageDays =
    typeof domainNode?.attributes?.domain_age_days === "number"
      ? domainNode.attributes.domain_age_days
      : null;
  const tlsValid = Boolean(domainNode?.attributes?.tls_valid);
  const govPortalVerified =
    govSig?.status === "observed" &&
    !govSig.reason.toLowerCase().includes("not live portal verified");
  const govWebPublished =
    govSig?.status === "observed" &&
    govSig.reason.toLowerCase().includes("not live portal verified");

  if (!webSig || webSig.status === "missing") {
    return {
      stepNumber: 2,
      stepTitle: "Website Check",
      status: "amber",
      mainValue: "No Website Found",
      shortLabel: "Too little info found",
      oneLineReason:
        "We couldn't find an official website for this charity, so we can't check its history online.",
      sourceUrl: null,
      edgeId: edge?.edge_id || null,
    };
  }

  if (webSig.status === "unavailable") {
    return {
      stepNumber: 2,
      stepTitle: "Website Check",
      status: "amber",
      mainValue: domainName || "Website Check",
      shortLabel: "Not checked in this version",
      oneLineReason:
        "We couldn't reach the website right now to check how old it is or whether its security lock is valid.",
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  if (ageDays !== null && ageDays < 60) {
    return {
      stepNumber: 2,
      stepTitle: "Website Check",
      status: "red",
      mainValue: domainName || "New Website",
      shortLabel: `Very new (${formatShortAge(ageDays)})`,
      oneLineReason: `This website was created only ${formatDaysToPlainAge(ageDays)}, which can be a sign of a temporary or copycat page.`,
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  if (ageDays !== null && ageDays >= 180 && tlsValid) {
    const govPhrase = govPortalVerified
      ? " and an NGO Darpan index listing"
      : govWebPublished
        ? " and a web-published Darpan ID (not live portal verified)"
        : "";
    return {
      stepNumber: 2,
      stepTitle: "Website Check",
      status: "green",
      mainValue: domainName || "Verified Website",
      shortLabel: `${formatShortAge(ageDays)}, safe`,
      oneLineReason: `Website looks real and established (${formatDaysToPlainAge(ageDays)}) with a valid security lock${govPhrase}.`,
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  return {
    stepNumber: 2,
    stepTitle: "Website Check",
    status: "amber",
    mainValue: domainName || "Website Found",
    shortLabel:
      ageDays !== null
        ? formatDaysToPlainAge(ageDays)
        : tlsValid
          ? "Security lock OK, age hidden"
          : "Needs quick check",
    oneLineReason: translateTechnicalText(webSig.reason),
    sourceUrl,
    edgeId: edge?.edge_id || null,
  };
}

function buildCard3UpiMatch(
  report: InvestigationReport,
  domainNode: GraphNodeData | undefined
): SimpleChainCard {
  const { risk, graph } = report;
  const paySig = getSignal(risk.signals, "payment_consistency");
  const edge = findEdgeByRelation(graph.edges, ["COLLECTS_VIA"]);
  const ageDays =
    typeof domainNode?.attributes?.domain_age_days === "number"
      ? domainNode.attributes.domain_age_days
      : null;
  const sourceUrl =
    edge?.source_url || (domainNode?.label ? `https://${domainNode.label}` : null);

  if (!paySig || paySig.status === "missing") {
    return {
      stepNumber: 3,
      stepTitle: "UPI ID Match",
      status: "amber",
      mainValue: "Not Checked",
      shortLabel: "No website to match",
      oneLineReason:
        "There was no official website or public listing available to double-check this UPI ID.",
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  if (paySig.status === "contradictory") {
    return {
      stepNumber: 3,
      stepTitle: "UPI ID Match",
      status: "red",
      mainValue: "Mismatch Found",
      shortLabel: "Site lists other ID",
      oneLineReason:
        "This UPI ID is not listed on the website we checked—the website shows a different payment ID instead.",
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  if (paySig.status === "observed") {
    if ((paySig.risk_score ?? 0) === 0) {
      return {
        stepNumber: 3,
        stepTitle: "UPI ID Match",
        status: "green",
        mainValue: "Matches Website",
        shortLabel: "Listed on official site",
        oneLineReason:
          "We found this exact UPI ID listed publicly on the organisation's official website.",
        sourceUrl,
        edgeId: edge?.edge_id || null,
      };
    }
    if ((paySig.risk_score ?? 1) <= 0.35) {
      return {
        stepNumber: 3,
        stepTitle: "UPI ID Match",
        status: "green",
        mainValue: "Listed Publicly",
        shortLabel: "Personal handle style",
        oneLineReason:
          "This UPI ID appears in public pages, though it uses a personal-style handle—confirm the recipient name in your UPI app.",
        sourceUrl,
        edgeId: edge?.edge_id || null,
      };
    }
  }

  if (paySig.status === "manual_review") {
    const isFreshSite = ageDays !== null && ageDays < 60;
    return {
      stepNumber: 3,
      stepTitle: "UPI ID Match",
      status: isFreshSite ? "red" : "amber",
      mainValue: isFreshSite ? "Cannot Trust Site" : "Needs Confirmation",
      shortLabel: isFreshSite ? "New site self-claim" : "Site not confirmed",
      oneLineReason:
        "This UPI ID appears on the website, but the website itself isn't independently confirmed yet.",
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  if (paySig.status === "not_found") {
    return {
      stepNumber: 3,
      stepTitle: "UPI ID Match",
      status: "amber",
      mainValue: "Not Listed",
      shortLabel: "Not listed publicly",
      oneLineReason:
        "We checked the website pages, and no UPI payment ID was publicly listed there.",
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  if (paySig.status === "unavailable") {
    return {
      stepNumber: 3,
      stepTitle: "UPI ID Match",
      status: "amber",
      mainValue: "Could Not Check",
      shortLabel: "Not checked in this version",
      oneLineReason:
        "The website blocked automated reading or was unreachable, so we couldn't verify whether this UPI ID is listed there.",
      sourceUrl,
      edgeId: edge?.edge_id || null,
    };
  }

  return {
    stepNumber: 3,
    stepTitle: "UPI ID Match",
    status: "amber",
    mainValue: "Needs Check",
    shortLabel: "Check before paying",
    oneLineReason: translateTechnicalText(paySig.reason),
    sourceUrl,
    edgeId: edge?.edge_id || null,
  };
}

function buildCard4SafetyWarnings(report: InvestigationReport): SimpleChainCard {
  const { risk, graph } = report;
  const advSig = getSignal(risk.signals, "adverse_media");
  const edge = findEdgeByRelation(graph.edges, ["FLAGGED_IN"]);

  if (advSig?.status === "observed" && (advSig.risk_score ?? 0) >= 0.8) {
    return {
      stepNumber: 4,
      stepTitle: "Safety Warnings",
      status: "red",
      mainValue: "Fraud Alert",
      shortLabel: "Scam report found",
      oneLineReason:
        "A credible news report or official notice matched this charity or payment ID—do not donate before checking.",
      sourceUrl: edge?.source_url || null,
      edgeId: edge?.edge_id || null,
    };
  }

  if (advSig?.status === "manual_review") {
    return {
      stepNumber: 4,
      stepTitle: "Safety Warnings",
      status: "amber",
      mainValue: "Complaint Found",
      shortLabel: "Unverified dispute",
      oneLineReason:
        "An unverified online complaint or forum mention was found—check carefully before paying.",
      sourceUrl: edge?.source_url || null,
      edgeId: edge?.edge_id || null,
    };
  }

  if (advSig?.status === "observed" && (advSig.risk_score ?? 0) === 0) {
    return {
      stepNumber: 4,
      stepTitle: "Safety Warnings",
      status: "green",
      mainValue: "None Found",
      shortLabel: "No scam reports",
      oneLineReason:
        "We searched public news and fraud advisories and found no scam reports for this request.",
      sourceUrl: edge?.source_url || null,
      edgeId: edge?.edge_id || null,
    };
  }

  return {
    stepNumber: 4,
    stepTitle: "Safety Warnings",
    status: "amber",
    mainValue: "Not Checked",
    shortLabel:
      advSig?.status === "unavailable"
        ? "Not checked in this version"
        : "Too little info found",
    oneLineReason:
      "Safety warning search couldn't run right now, so we couldn't check for past fraud reports.",
    sourceUrl: edge?.source_url || null,
    edgeId: edge?.edge_id || null,
  };
}

function buildActions(risk: RiskAssessment, report: InvestigationReport): string[] {
  const { claim } = report;
  if (risk.risk_band === "high_risk") {
    if (risk.hard_rule_triggered === "HR-1_VERIFIED_DOMAIN_VPA_CONTRADICTION") {
      return [
        "Stop and do not send money using this QR code or UPI link yet.",
        "Open the charity's official website yourself (or call their official phone number) to check which UPI ID is genuine.",
        "If someone forwarded this QR to you in a chat, confirm with them before paying.",
      ];
    }
    return [
      "Do not send money using this payment request right now.",
      "Look up the organisation independently on a search engine and contact them using an official number.",
      "If you already paid and suspect fraud, call India's cybercrime helpline 1930 or report at cybercrime.gov.in.",
    ];
  }

  if (risk.risk_band === "caution") {
    return [
      `Check the recipient name shown inside your UPI app before entering your PIN for ${claim.pa}.`,
      "Call or message the organiser using a phone number or website you found yourself—not from the forwarded message.",
      "Ask them to confirm this exact UPI ID before you send a larger donation.",
    ];
  }

  if (risk.risk_band === "insufficient_evidence") {
    return [
      "Pause before paying—we couldn't find enough public information online to verify this request.",
      "Ask the organiser for their official website, registration number, or past charity photos before donating.",
      `If you still choose to pay, check the recipient name your UPI app displays for ${claim.pa} before entering your PIN.`,
    ];
  }

  return [
    `Before entering your PIN, make sure your UPI app shows ${claim.pn || "the expected organisation name"} as the recipient.`,
    "Save a screenshot of your payment confirmation for your records.",
    "Remember: automated tools cannot check private bank account owner names, so your UPI app's final name screen is the best last check.",
  ];
}

export function mapReportToPlainEnglish(report: InvestigationReport): PlainEnglishSummary {
  const domainNode = report.graph.nodes.find((n) => n.type === "domain");

  return {
    banner: mapBanner(report),
    cards: [
      buildCard1PaymentRequest(report),
      buildCard2WebsiteCheck(report, domainNode),
      buildCard3UpiMatch(report, domainNode),
      buildCard4SafetyWarnings(report),
    ],
    actions: buildActions(report.risk, report).slice(0, 3),
  };
}
