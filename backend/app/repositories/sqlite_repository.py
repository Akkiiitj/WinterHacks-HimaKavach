from pathlib import Path
import sqlite3

from app.models.investigation import InvestigationReport
from app.repositories.base import InvestigationRepository


class SqliteInvestigationRepository(InvestigationRepository):
    """Local SQLite persistence storing full InvestigationReport JSON."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS investigations (
                    investigation_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    pa TEXT NOT NULL,
                    risk_band TEXT NOT NULL,
                    coverage_band TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def save(self, report: InvestigationReport) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO investigations (
                    investigation_id, created_at, updated_at, pa, risk_band, coverage_band, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(investigation_id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    risk_band = excluded.risk_band,
                    coverage_band = excluded.coverage_band,
                    payload_json = excluded.payload_json
                """,
                (
                    report.investigation_id,
                    report.created_at.isoformat(),
                    report.updated_at.isoformat(),
                    report.claim.pa,
                    report.risk.risk_band,
                    report.risk.coverage_band,
                    report.model_dump_json(),
                ),
            )
            conn.commit()

    def get(self, investigation_id: str) -> InvestigationReport | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM investigations WHERE investigation_id = ?",
                (investigation_id,),
            ).fetchone()
        if not row:
            return None
        return InvestigationReport.model_validate_json(row[0])

    def ping(self) -> bool:
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False
