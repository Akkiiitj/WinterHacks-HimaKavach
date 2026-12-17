import { Fragment, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ExternalLink,
  ShieldAlert,
  X,
} from "lucide-react";
import type { SimpleChainCard, SimpleStatusColor } from "../utils/plainEnglish";

interface SimpleChainProps {
  investigationId: string;
  cards: [SimpleChainCard, SimpleChainCard, SimpleChainCard, SimpleChainCard];
}

const CARD_STYLES: Record<
  SimpleStatusColor,
  {
    pillBg: string;
    pillText: string;
    badgeBg: string;
    badgeLabel: string;
    dot: string;
  }
> = {
  green: {
    pillBg: "bg-[#ECF7F1]",
    pillText: "text-[#1D6B48]",
    badgeBg: "bg-[#ECF7F1] text-[#1D6B48]",
    badgeLabel: "Safe / Verified",
    dot: "bg-[#1D6B48]",
  },
  amber: {
    pillBg: "bg-[#FFF6E0]",
    pillText: "text-[#9A5B00]",
    badgeBg: "bg-[#FFF6E0] text-[#9A5B00]",
    badgeLabel: "Check First",
    dot: "bg-[#9A5B00]",
  },
  red: {
    pillBg: "bg-[#FDF0EE]",
    pillText: "text-[#B42318]",
    badgeBg: "bg-[#FDF0EE] text-[#B42318]",
    badgeLabel: "Warning",
    dot: "bg-[#B42318]",
  },
};

function CornerStatusBadge({ status }: { status: SimpleStatusColor }) {
  if (status === "green") {
    return (
      <span
        className="h-6 w-6 rounded-full bg-[#ECF7F1] text-[#1D6B48] flex items-center justify-center shrink-0"
        aria-label="Verified"
      >
        <Check className="h-3.5 w-3.5" strokeWidth={2.6} />
      </span>
    );
  }
  if (status === "red") {
    return (
      <span
        className="h-6 w-6 rounded-full bg-[#FDF0EE] text-[#B42318] flex items-center justify-center shrink-0"
        aria-label="Warning"
      >
        <ShieldAlert className="h-3.5 w-3.5" />
      </span>
    );
  }
  return (
    <span
      className="h-6 w-6 rounded-full bg-[#FFF6E0] text-[#9A5B00] flex items-center justify-center shrink-0"
      aria-label="Check First"
    >
      <AlertTriangle className="h-3.5 w-3.5" />
    </span>
  );
}

export function SimpleChain({ investigationId, cards }: SimpleChainProps) {
  const [activeStep, setActiveStep] = useState<number | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  useEffect(() => {
    setActiveStep(null);
  }, [investigationId]);

  useEffect(() => {
    function handleOutsideClick(e: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setActiveStep(null);
      }
    }
    document.addEventListener("mousedown", handleOutsideClick);
    return () => document.removeEventListener("mousedown", handleOutsideClick);
  }, []);

  function goToGraphEdge(edgeId: string | null) {
    const query = edgeId ? `?edge=${encodeURIComponent(edgeId)}` : "";
    navigate(`/postmortem/${encodeURIComponent(investigationId)}${query}`, {
      state: { highlightEdgeId: edgeId },
    });
  }

  return (
    <div ref={containerRef} className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[18px] sm:text-[20px] font-bold text-[#231F1A]">
          How We Checked This
        </h3>
        <span className="text-[14px] text-[#635C52] font-medium">
          Tap any box to see proof.
        </span>
      </div>

      <div className="flex flex-col lg:flex-row lg:items-stretch gap-3">
        {cards.map((card, index) => {
          const style = CARD_STYLES[card.status];
          const isOpen = activeStep === card.stepNumber;

          return (
            <Fragment key={card.stepNumber}>
              <div className="relative flex-1 min-w-0">
                <button
                  type="button"
                  onClick={() => setActiveStep(isOpen ? null : card.stepNumber)}
                  aria-expanded={isOpen}
                  className={`w-full h-full text-left rounded-[18px] border bg-[#FFFFFF] p-4 transition winter-card-shadow ${
                    isOpen
                      ? "border-[#F4B41A] ring-2 ring-[#F4B41A]/35"
                      : "border-[#e2e8f0] hover:border-[#cbd5e1]"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2 mb-2.5">
                    <span className="text-[16px] font-bold text-[#231F1A] leading-snug">
                      {card.stepNumber}. {card.stepTitle}
                    </span>
                    <CornerStatusBadge status={card.status} />
                  </div>

                  <div
                    className="text-[16px] font-bold text-[#231F1A] truncate"
                    title={card.mainValue}
                  >
                    {card.mainValue}
                  </div>

                  <div className="mt-2.5">
                    <span
                      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[13px] font-medium ${style.pillBg} ${style.pillText}`}
                    >
                      <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${style.dot}`} />
                      {card.shortLabel}
                    </span>
                  </div>
                </button>

                {isOpen && (
                  <div
                    role="dialog"
                    aria-label={`${card.stepTitle} proof`}
                    className="mt-2 lg:absolute lg:left-0 lg:top-full lg:z-30 lg:mt-2 w-full lg:min-w-[310px] rounded-[18px] border border-[#e2e8f0] bg-[#FFFFFF] p-4 sm:p-5 shadow-xl space-y-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[13px] font-semibold ${style.badgeBg}`}
                      >
                        {style.badgeLabel}
                      </span>
                      <button
                        type="button"
                        onClick={() => setActiveStep(null)}
                        className="rounded-full p-1 text-[#635C52] hover:bg-[#f8fafc] hover:text-[#231F1A]"
                        aria-label="Close proof details"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </div>

                    <p className="text-[16px] text-[#231F1A] leading-[1.6]">
                      {card.oneLineReason}
                    </p>

                    {card.sourceUrl && (
                      <a
                        href={card.sourceUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 text-[14px] font-medium text-[#1d4d3e] underline decoration-[#1d4d3e]/40 underline-offset-2 hover:text-[#231F1A] break-all"
                      >
                        <ExternalLink className="h-4 w-4 shrink-0" />
                        {card.sourceUrl}
                      </a>
                    )}

                    <div className="pt-2 border-t border-[#e2e8f0]">
                      <button
                        type="button"
                        onClick={() => goToGraphEdge(card.edgeId)}
                        className="inline-flex items-center gap-1.5 text-[14px] font-semibold text-[#1d4d3e] hover:text-[#9A5B00] transition"
                      >
                        See in full graph
                        <ArrowRight className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {index < cards.length - 1 && (
                <div
                  className="hidden lg:flex items-center justify-center text-[#635C52] shrink-0"
                  aria-hidden="true"
                >
                  <ArrowRight className="h-4 w-4" />
                </div>
              )}
            </Fragment>
          );
        })}
      </div>
    </div>
  );
}
