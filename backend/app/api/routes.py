from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.config.settings import Settings, get_settings
from app.models.evidence import EvidenceRecord
from app.models.graph import EvidenceGraphPayload
from app.models.investigation import InvestigationReport
from app.repositories.base import InvestigationRepository
from app.repositories.dynamodb_repository import DynamoDbInvestigationRepository
from app.repositories.sqlite_repository import SqliteInvestigationRepository
from app.services.investigation_service import run_investigation
from app.services.qr_extractor import QrExtractionError

router = APIRouter()


def get_repository(settings: Settings = Depends(get_settings)) -> InvestigationRepository:
    if settings.storage_backend.lower() == "dynamodb":
        return DynamoDbInvestigationRepository(
            table_name=settings.dynamodb_table_name,
            region_name=settings.aws_region,
        )
    return SqliteInvestigationRepository(db_path=settings.sqlite_db_path)


@router.get("/health")
def health(settings: Settings = Depends(get_settings)):
    return {"status": "ok", "service": "winterguard-upi", "version": settings.app_version}


@router.get("/ready")
def ready(
    settings: Settings = Depends(get_settings),
    repo: InvestigationRepository = Depends(get_repository),
):
    db_ok = repo.ping()
    return {
        "status": "ready" if db_ok else "degraded",
        "database_ok": db_ok,
        "storage_backend": settings.storage_backend,
        "tavily_configured": bool((settings.tavily_api_key or "").strip()),
        "bedrock_explainer_enabled": settings.enable_bedrock_explainer,
        "llm_query_planner_enabled": settings.enable_llm_query_planner,
    }


@router.post("/api/v1/investigations", response_model=InvestigationReport, status_code=201)
async def create_investigation(
    qr_image: UploadFile | None = File(default=None),
    upi_uri: str | None = Form(default=None),
    campaign_url: str | None = Form(default=None),
    user_observed_screen_text: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
    repo: InvestigationRepository = Depends(get_repository),
):
    qr_bytes: bytes | None = None
    if qr_image is not None:
        qr_bytes = await qr_image.read()
        if not qr_bytes:
            qr_bytes = None

    try:
        return await run_investigation(
            settings=settings,
            repository=repo,
            qr_image_bytes=qr_bytes,
            upi_uri=upi_uri,
            campaign_url=campaign_url,
            user_observed_screen_text=user_observed_screen_text,
        )
    except (QrExtractionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/investigations/{investigation_id}", response_model=InvestigationReport)
def get_investigation(
    investigation_id: str,
    repo: InvestigationRepository = Depends(get_repository),
):
    report = repo.get(investigation_id)
    if not report:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    return report


@router.get("/api/v1/investigations/{investigation_id}/graph", response_model=EvidenceGraphPayload)
def get_investigation_graph(
    investigation_id: str,
    repo: InvestigationRepository = Depends(get_repository),
):
    report = repo.get(investigation_id)
    if not report:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    return report.graph


@router.get("/api/v1/investigations/{investigation_id}/evidence", response_model=list[EvidenceRecord])
def get_investigation_evidence(
    investigation_id: str,
    repo: InvestigationRepository = Depends(get_repository),
):
    report = repo.get(investigation_id)
    if not report:
        raise HTTPException(status_code=404, detail="Investigation not found.")
    return report.evidence_records
