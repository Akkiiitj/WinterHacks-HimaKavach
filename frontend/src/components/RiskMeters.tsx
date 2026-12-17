import type { RiskAssessment } from "../types";

const BAND_STYLES: Record<
  RiskAssessment["risk_band"],
  { badge: string; label: string; bar: string }
> = {
  lower_observed_risk: {
    badge: "bg-[#ecf7f1] text-[#1d6b48] border-[#cbe7d7]",
    label: "Lower Observed Risk",
    bar: "bg-[#1d6b48]",
  },
  caution: {
    badge: "bg-[#fff6e0] text-[#9a5b00] border-[#f0dcaa]",
    label: "Caution — Verify Linkage",
    bar: "bg-[#f4b41a]",
  },
  high_risk: {
    badge: "bg-[#fdf0ee] text-[#b42318] border-[#f3c9c3]",
    label: "High Risk — Contradiction / Warning",
    bar: "bg-[#b42318]",
  },
  insufficient_evidence: {
    badge: "bg-[#f1ede6] text-[#635c52] border-[#e8e1d5]",
    label: "Insufficient Evidence — Verify Directly",
    bar: "bg-[#9b9183]",
  },
};

export function RiskMeters({ risk }: { risk: RiskAssessment }) {
  const style = BAND_STYLES[risk.risk_band];
  const riskPct = risk.risk_score !== null ? Math.round(risk.risk_score * 100) : null;
  const covPct = Math.round(risk.coverage_score * 100);

  return (
    <div className="rounded-[18px] border border-[#e2e8f0] bg-[#ffffff] p-5 space-y-4 winter-card-shadow">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className={`inline-flex items-center rounded-full border px-3.5 py-1 text-xs font-bold ${style.badge}`}>
          {style.label}
        </span>
        {risk.hard_rule_triggered && (
          <span className="rounded-full bg-[#fdf0ee] border border-[#f3c9c3] px-3 py-1 text-[11px] font-mono font-semibold text-[#b42318]">
            Override: {risk.hard_rule_triggered}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        <div>
          <div className="flex justify-between text-xs mb-1.5">
            <span className="text-[#231f1a] font-semibold">Observed Risk Score (R)</span>
            <span className="font-mono font-bold text-[#231f1a]">
              {riskPct !== null ? `${riskPct}% (${risk.risk_score?.toFixed(2)})` : "N/A"}
            </span>
          </div>
          <div className="h-3 w-full rounded-full bg-[#f1ede6] overflow-hidden">
            <div
              className={`h-full ${style.bar} transition-all rounded-full`}
              style={{ width: `${riskPct ?? 0}%` }}
            />
          </div>
          <p className="mt-1.5 text-[12px] text-[#635c52]">
            Computed only across assessed applicable signals (unavailable/missing excluded).
          </p>
        </div>

        <div>
          <div className="flex justify-between text-xs mb-1.5">
            <span className="text-[#231f1a] font-semibold">
              Evidence Coverage ({risk.coverage_band.replace("_", " ")})
            </span>
            <span className="font-mono font-bold text-[#231f1a]">
              {covPct}% ({risk.coverage_score.toFixed(2)})
            </span>
          </div>
          <div className="h-3 w-full rounded-full bg-[#f1ede6] overflow-hidden">
            <div
              className="h-full bg-[#f4b41a] transition-all rounded-full"
              style={{ width: `${covPct}%` }}
            />
          </div>
          <p className="mt-1.5 text-[12px] text-[#635c52]">
            V1 max coverage is 90% because bank-KYC PSP integration is unavailable in V1.
          </p>
        </div>
      </div>
    </div>
  );
}
