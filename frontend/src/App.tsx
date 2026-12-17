import { useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Lock, ShieldCheck } from "lucide-react";
import { PostmortemPage } from "./pages/PostmortemPage";
import { SimpleCheckPage } from "./pages/SimpleCheckPage";
import type { InvestigationReport } from "./types";

function WinterHeaderAccents() {
  return (
    <div className="pointer-events-none select-none absolute inset-0 overflow-hidden" aria-hidden="true">
      {/* Top-left faint snowflake + gold four-point sparkle */}
      <svg
        className="absolute -top-2 left-3 h-16 w-16 text-[#1d4d3e] opacity-[0.13]"
        viewBox="0 0 64 64"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      >
        <path d="M32 8v48M11.2 20l41.6 24M52.8 20L11.2 44" />
        <path d="M26 13l6 5 6-5M26 51l6-5 6 5M14 27l6-3-2-6M50 37l-6 3 2 6M50 27l-6-3 2-6M14 37l6 3-2 6" />
      </svg>
      <svg
        className="absolute top-3 left-20 h-4 w-4 text-[#f4b41a] opacity-[0.24]"
        viewBox="0 0 24 24"
        fill="currentColor"
      >
        <path d="M12 2l2.2 7.8L22 12l-7.8 2.2L12 22l-2.2-7.8L2 12l7.8-2.2L12 2z" />
      </svg>

      {/* Top-right faint gold sparkles + snowflake */}
      <svg
        className="absolute top-2 right-24 h-5 w-5 text-[#f4b41a] opacity-[0.22]"
        viewBox="0 0 24 24"
        fill="currentColor"
      >
        <path d="M12 2l2.2 7.8L22 12l-7.8 2.2L12 22l-2.2-7.8L2 12l7.8-2.2L12 2z" />
      </svg>
      <svg
        className="hidden sm:block absolute -bottom-2 right-5 h-16 w-16 text-[#1d4d3e] opacity-[0.12]"
        viewBox="0 0 64 64"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      >
        <path d="M32 10v44M13 21l38 22M51 21L13 43" />
        <path d="M27 15l5 4 5-4M27 49l5-4 5 4M16 26l5-2-1-5M48 38l-5 2 1 5" />
      </svg>
    </div>
  );
}

export default function App() {
  const [qrFile, setQrFile] = useState<File | null>(null);
  const [upiUri, setUpiUri] = useState("");
  const [campaignUrl, setCampaignUrl] = useState("");
  const [screenText, setScreenText] = useState("");
  const [report, setReport] = useState<InvestigationReport | null>(null);
  const location = useLocation();
  const isPostmortem = location.pathname.startsWith("/postmortem");

  return (
    <div className="min-h-screen bg-[#f8fafc] text-[#231F1A] flex flex-col">
      <div className="bg-gradient-to-b from-[#eef4fa] to-[#f8fafc]">
        <header className="relative border-b border-[#e2e8f0] bg-white/[0.78] backdrop-blur-[10px]">
          <WinterHeaderAccents />
          <div
            className={`relative z-10 ${isPostmortem ? "max-w-7xl" : "max-w-5xl"} mx-auto px-4 sm:px-6 py-4 sm:py-5 flex flex-wrap items-center justify-between gap-4`}
          >
            <Link to="/" className="flex items-center gap-3.5 hover:opacity-90 transition">
              <div className="h-11 w-11 rounded-[14px] bg-[#F4B41A] flex items-center justify-center shadow-sm shrink-0">
                <ShieldCheck className="h-6 w-6 text-[#231F1A]" strokeWidth={2.2} />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2 mb-0.5">
                  <h1 className="text-xl sm:text-2xl font-extrabold tracking-tight text-[#1d4d3e]">
                    WinterGuard
                  </h1>
                  <span className="inline-flex items-center rounded-full bg-[#e8f1fb] px-2.5 py-0.5 text-[11px] font-semibold text-[#1d4d3e]">
                    ✦ Winter &amp; New Year Giving • 2026–27
                  </span>
                </div>
                <p className="text-sm text-[#635C52] font-medium">
                  Give to the right cause, never a scam.
                </p>
              </div>
            </Link>

            <span className="inline-flex items-center gap-2 rounded-full border border-[#e2e8f0] bg-[#FFFFFF] px-3.5 py-1.5 text-[13px] font-medium text-[#231F1A] winter-card-shadow">
              <Lock className="h-3.5 w-3.5 text-[#1d4d3e]" />
              {isPostmortem
                ? "Zero Hardcoded Verdicts • Deterministic Risk & Coverage"
                : "Private • Screenshots are never saved"}
            </span>
          </div>
        </header>
      </div>

      <main
        className={`${isPostmortem ? "max-w-7xl" : "max-w-5xl"} mx-auto w-full px-4 sm:px-6 py-6 sm:py-8 flex-1`}
      >
        <Routes>
          <Route
            path="/"
            element={
              <SimpleCheckPage
                qrFile={qrFile}
                setQrFile={setQrFile}
                upiUri={upiUri}
                setUpiUri={setUpiUri}
                campaignUrl={campaignUrl}
                setCampaignUrl={setCampaignUrl}
                screenText={screenText}
                setScreenText={setScreenText}
                report={report}
                onReportCreated={setReport}
              />
            }
          />
          <Route
            path="/postmortem/:id"
            element={
              <PostmortemPage
                cachedReport={report}
                onReportLoaded={setReport}
              />
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>

      <footer className="mx-auto w-full max-w-5xl px-4 sm:px-6 pb-8 pt-2 text-center text-xs text-[#635C52]">
        WinterGuard UPI verification • Automated checks help spot mismatches, and never replace checking the recipient name inside your payment app.
      </footer>
    </div>
  );
}
