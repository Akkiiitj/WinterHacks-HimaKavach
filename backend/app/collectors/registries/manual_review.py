from datetime import datetime, timezone
from app.models.evidence import EvidenceRecord, EvidenceStatus
from app.models.investigation import ParsedUpiClaim


def collect_manual_review_notes(claim: ParsedUpiClaim) -> list[EvidenceRecord]:
    """Record items explicitly requiring human verification (e.g., donor-provided OCR text)."""
    now = datetime.now(timezone.utc)
    records: list[EvidenceRecord] = []

    if claim.user_observed_screen_text:
        records.append(
            EvidenceRecord(
                evidence_id="ev_manual_ocr_note",
                collector="manual_review",
                signal_key="public_entity_linkage",
                status=EvidenceStatus.MANUAL_REVIEW,
                excerpt=(
                    f"Donor-supplied pre-PIN screen text ('{claim.user_observed_screen_text}') recorded "
                    "as user observation only—not bank-verified PSP KYC."
                ),
                retrieved_at=now,
                adapter_mode="user_observed_screen_text",
                confidence=0.5,
                metadata={"user_observed_screen_text": claim.user_observed_screen_text},
            )
        )
    return records
