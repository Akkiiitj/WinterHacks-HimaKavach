import { useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileUp,
  Loader2,
  Plus,
  ShieldAlert,
  X,
} from "lucide-react";
import { createInvestigation } from "../api/client";
import { SimpleChain } from "../components/SimpleChain";
import type { InvestigationReport } from "../types";
import { mapReportToPlainEnglish, type SimpleStatusColor } from "../utils/plainEnglish";

interface SimpleCheckPageProps {
  qrFile: File | null;
  setQrFile: (file: File | null) => void;
  upiUri: string;
  setUpiUri: (val: string) => void;
  campaignUrl: string;
  setCampaignUrl: (val: string) => void;
  screenText: string;
  setScreenText: (val: string) => void;
  report: InvestigationReport | null;
  onReportCreated: (report: InvestigationReport) => void;
}

const BANNER_STYLES: Record<
  SimpleStatusColor,
  {
    container: string;
    title: string;
    subtitle: string;
    iconBg: string;
  }
> = {
  green: {
    container: "bg-[#ECF7F1] border border-[#CBE7D7] border-l-[5px] border-l-[#1D6B48]",
    title: "text-[#1D6B48]",
    subtitle: "text-[#231F1A]",
    iconBg: "bg-[#1D6B48] text-white",
  },
  amber: {
    container: "bg-[#FFF6E0] border border-[#F0DCAA] border-l-[5px] border-l-[#9A5B00]",
    title: "text-[#9A5B00]",
    subtitle: "text-[#231F1A]",
    iconBg: "bg-[#9A5B00] text-white",
  },
  red: {
    container: "bg-[#FDF0EE] border border-[#F3C9C3] border-l-[5px] border-l-[#B42318]",
    title: "text-[#B42318]",
    subtitle: "text-[#231F1A]",
    iconBg: "bg-[#B42318] text-white",
  },
};

export function SimpleCheckPage({
  qrFile,
  setQrFile,
  upiUri,
  setUpiUri,
  campaignUrl,
  setCampaignUrl,
  screenText,
  setScreenText,
  report,
  onReportCreated,
}: SimpleCheckPageProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showOptional, setShowOptional] = useState(
    () => Boolean(campaignUrl.trim() || screenText.trim())
  );
  const navigate = useNavigate();

  const summary = useMemo(
    () => (report ? mapReportToPlainEnglish(report) : null),
    [report]
  );

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await createInvestigation({
        qrFile,
        upiUri,
        campaignUrl,
        userObservedScreenText: screenText,
      });
      onReportCreated(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not complete the check.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-6 sm:space-y-7">
      {/* 1. Clean Pure White Input Card */}
      <section className="rounded-[20px] border border-[#e2e8f0] bg-[#FFFFFF] p-5 sm:p-7 winter-card-shadow">
        <div className="mb-5">
          <h2 className="text-lg sm:text-xl font-bold text-[#231F1A]">
            Check a Donation QR or Payment Link
          </h2>
          <p className="text-[16px] text-[#635C52] mt-1 leading-[1.6]">
            Upload a screenshot of the QR code or paste the payment link to check if it matches the charity&apos;s real website.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Primary Field 1: Upload QR */}
          <div>
            <label className="block rounded-[12px] border-2 border-dashed border-[#e2e8f0] bg-[#f8fafc] p-4 sm:p-5 cursor-pointer hover:border-[#F4B41A] transition">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3.5 min-w-0">
                  <div className="h-11 w-11 rounded-[12px] bg-[#FFF3CC] flex items-center justify-center shrink-0">
                    <FileUp className="h-5 w-5 text-[#1d4d3e]" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-[16px] font-semibold text-[#231F1A] truncate">
                      {qrFile ? qrFile.name : "Upload Donation QR Screenshot"}
                    </div>
                    <div className="text-[14px] text-[#635C52]">
                      PNG, JPG, or WEBP • Checked in memory and never stored
                    </div>
                  </div>
                </div>
                {qrFile && (
                  <button
                    type="button"
                    onClick={(ev) => {
                      ev.preventDefault();
                      setQrFile(null);
                    }}
                    className="rounded-full p-1.5 text-[#635C52] hover:bg-[#e2e8f0]/70 hover:text-[#231F1A]"
                    aria-label="Remove selected QR screenshot"
                  >
                    <X className="h-4 w-4" />
                  </button>
                )}
              </div>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                className="hidden"
                onChange={(e) => setQrFile(e.target.files?.[0] || null)}
              />
            </label>
            <p className="mt-1.5 text-[14px] text-[#635C52]">
              Checking a winter blanket drive or New Year fundraiser? Upload the QR to verify.
            </p>
          </div>

          {/* Primary Field 2: Raw UPI Link */}
          <div>
            <label htmlFor="upi-uri-input" className="block text-[15px] font-semibold text-[#231F1A] mb-1.5">
              Or paste payment link
            </label>
            <input
              id="upi-uri-input"
              type="text"
              value={upiUri}
              onChange={(e) => setUpiUri(e.target.value)}
              placeholder="upi://pay?pa=example@sbi&pn=Relief%20Trust"
              className="w-full rounded-[12px] border border-[#e2e8f0] bg-[#FFFFFF] px-4 py-3 text-[16px] text-[#231F1A] placeholder:text-[#635C52]/65 focus:border-[#F4B41A] focus:outline-none focus:ring-2 focus:ring-[#F4B41A]/30 transition"
            />
          </div>

          {/* Collapsible Optional Fields Toggle */}
          <div className="pt-1">
            <button
              type="button"
              onClick={() => setShowOptional((prev) => !prev)}
              aria-expanded={showOptional}
              className="inline-flex items-center gap-1.5 text-[15px] font-semibold text-[#1d4d3e] hover:text-[#231F1A] transition"
            >
              {showOptional ? (
                <ChevronUp className="h-4 w-4 text-[#1d4d3e]" />
              ) : (
                <Plus className="h-4 w-4 text-[#1d4d3e]" />
              )}
              {showOptional ? "Hide extra details" : "Add more details (optional)"}
              {!showOptional && <ChevronDown className="h-4 w-4" />}
            </button>

            {showOptional && (
              <div className="mt-3 rounded-[14px] border border-[#e2e8f0] bg-[#f8fafc] p-4 grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label htmlFor="campaign-url-input" className="block text-[14px] font-semibold text-[#231F1A] mb-1.5">
                    Charity or Campaign Website URL
                  </label>
                  <input
                    id="campaign-url-input"
                    type="text"
                    value={campaignUrl}
                    onChange={(e) => setCampaignUrl(e.target.value)}
                    placeholder="https://example-ngo.org/donate"
                    className="w-full rounded-[12px] border border-[#e2e8f0] bg-[#FFFFFF] px-3.5 py-2.5 text-[16px] text-[#231F1A] placeholder:text-[#635C52]/65 focus:border-[#F4B41A] focus:outline-none focus:ring-2 focus:ring-[#F4B41A]/30 transition"
                  />
                </div>

                <div>
                  <label htmlFor="screen-text-input" className="block text-[14px] font-semibold text-[#231F1A] mb-1.5">
                    Payee name shown on your UPI app screen
                  </label>
                  <input
                    id="screen-text-input"
                    type="text"
                    value={screenText}
                    onChange={(e) => setScreenText(e.target.value)}
                    placeholder="e.g., SURESH KUMAR IYER"
                    className="w-full rounded-[12px] border border-[#e2e8f0] bg-[#FFFFFF] px-3.5 py-2.5 text-[16px] text-[#231F1A] placeholder:text-[#635C52]/65 focus:border-[#F4B41A] focus:outline-none focus:ring-2 focus:ring-[#F4B41A]/30 transition"
                  />
                </div>
              </div>
            )}
          </div>

          {/* Primary Marigold Gold CTA Button */}
          <button
            type="submit"
            disabled={loading || (!qrFile && !upiUri.trim())}
            className="w-full min-h-[52px] inline-flex items-center justify-center gap-2.5 rounded-[12px] bg-[#F4B41A] px-6 py-3.5 text-[16px] font-bold text-[#231F1A] hover:bg-[#E0A000] disabled:opacity-50 disabled:cursor-not-allowed transition shadow-sm"
          >
            {loading && <Loader2 className="h-5 w-5 animate-spin text-[#231F1A]" />}
            {loading ? "Checking Public Records..." : "Check If This Is Safe"}
          </button>
        </form>

        {error && (
          <div className="mt-4 rounded-[12px] border border-[#F3C9C3] bg-[#FDF0EE] px-4 py-3 text-[15px] text-[#B42318] flex items-center gap-2.5">
            <AlertTriangle className="h-5 w-5 shrink-0" />
            <span>{error}</span>
          </div>
        )}
      </section>

      {report && summary && (
        <div className="space-y-6">
          {/* 2. Solid Pastel Verdict Banner with 5px Left Accent Stripe */}
          {(() => {
            const style = BANNER_STYLES[summary.banner.color];
            return (
              <section className={`rounded-[20px] p-5 sm:p-6 winter-card-shadow ${style.container}`}>
                <div className="flex flex-col sm:flex-row sm:items-center gap-4">
                  <div className={`h-12 w-12 rounded-[14px] flex items-center justify-center shrink-0 ${style.iconBg}`}>
                    {summary.banner.color === "green" && <CheckCircle2 className="h-7 w-7" />}
                    {summary.banner.color === "amber" && <AlertTriangle className="h-7 w-7" />}
                    {summary.banner.color === "red" && <ShieldAlert className="h-7 w-7" />}
                  </div>
                  <div className="space-y-1">
                    <h2 className={`text-[24px] sm:text-[28px] font-extrabold tracking-tight leading-tight ${style.title}`}>
                      {summary.banner.title}
                    </h2>
                    <p className={`text-[16px] leading-[1.6] ${style.subtitle}`}>
                      {summary.banner.subtitle}
                    </p>
                  </div>
                </div>
              </section>
            );
          })()}

          {/* 3. 4-Step Horizontal Simple Chain */}
          <section className="rounded-[20px] border border-[#e2e8f0] bg-[#FFFFFF] p-5 sm:p-6 winter-card-shadow">
            <SimpleChain
              investigationId={report.investigation_id}
              cards={summary.cards}
            />
          </section>

          {/* 4. What you should do right now (Numbered circles 1, 2, 3 in #FFF3CC) */}
          <section className="rounded-[20px] border border-[#e2e8f0] bg-[#FFFFFF] p-5 sm:p-6 winter-card-shadow space-y-4">
            <h3 className="text-[18px] sm:text-[20px] font-bold text-[#231F1A]">
              What you should do right now
            </h3>
            <ol className="space-y-3.5">
              {summary.actions.map((action, idx) => (
                <li key={idx} className="flex items-start gap-3.5">
                  <span className="h-8 w-8 rounded-full bg-[#FFF3CC] border border-[#F0DCAA] text-[#231F1A] text-[15px] font-bold flex items-center justify-center shrink-0 mt-0.5">
                    {idx + 1}
                  </span>
                  <span className="text-[16px] sm:text-[17px] leading-[1.6] text-[#231F1A]">
                    {action}
                  </span>
                </li>
              ))}
            </ol>
          </section>

          {/* 5. Quiet Secondary Outlined Pill Link to Postmortem */}
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => navigate(`/postmortem/${encodeURIComponent(report.investigation_id)}`)}
              className="inline-flex items-center gap-2 rounded-full border border-[#e2e8f0] bg-[#FFFFFF] px-5 py-2.5 text-[14px] font-semibold text-[#1d4d3e] hover:border-[#cbd5e1] hover:bg-[#eef4fa] transition winter-card-shadow"
            >
              View Evidence &amp; Transparency →
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
