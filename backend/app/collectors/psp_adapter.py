from abc import ABC, abstractmethod
from datetime import datetime, timezone
import time

from app.models.evidence import CollectorOutcome, EvidenceRecord, EvidenceStatus


class BasePspAdapter(ABC):
    """Future-facing interface for authorised NPCI/PSP beneficiary-name verification."""

    @abstractmethod
    async def lookup_vpa(self, vpa: str) -> CollectorOutcome:
        raise NotImplementedError


class PspAdapter(BasePspAdapter):
    """V1 adapter: no direct PSP/bank integration is enabled.

    Never substitutes QR `pn` or user-provided OCR text as bank-verified KYC identity.
    """

    async def lookup_vpa(self, vpa: str) -> CollectorOutcome:
        t0 = time.perf_counter()
        now = datetime.now(timezone.utc)
        rec = EvidenceRecord(
            evidence_id="ev_psp_unavailable",
            collector="psp_adapter",
            signal_key="psp_bank_kyc",
            status=EvidenceStatus.UNAVAILABLE,
            excerpt=(
                f"Authorised bank/PSP KYC verification for '{vpa}' is unavailable in V1 "
                "(no live PSP integration configured; QR pn and OCR are never substituted)."
            ),
            retrieved_at=now,
            adapter_mode="unavailable_integration",
            confidence=0.0,
            metadata={"vpa": vpa},
        )
        return CollectorOutcome(
            collector="psp_adapter",
            status=EvidenceStatus.UNAVAILABLE,
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            error="No authorised PSP/bank integration in V1.",
            records=[rec],
        )
