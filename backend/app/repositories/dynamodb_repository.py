import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.models.investigation import InvestigationReport
from app.repositories.base import InvestigationRepository


class DynamoDbInvestigationRepository(InvestigationRepository):
    """AWS DynamoDB persistence storing full InvestigationReport JSON."""

    def __init__(self, table_name: str, region_name: str):
        self.table_name = table_name
        self.resource = boto3.resource("dynamodb", region_name=region_name)
        self.table = self.resource.Table(table_name)

    def save(self, report: InvestigationReport) -> None:
        self.table.put_item(
            Item={
                "investigation_id": report.investigation_id,
                "created_at": report.created_at.isoformat(),
                "updated_at": report.updated_at.isoformat(),
                "pa": report.claim.pa,
                "risk_band": report.risk.risk_band,
                "coverage_band": report.risk.coverage_band,
                "payload_json": report.model_dump_json(),
            }
        )

    def get(self, investigation_id: str) -> InvestigationReport | None:
        resp = self.table.get_item(Key={"investigation_id": investigation_id})
        item = resp.get("Item")
        if not item:
            return None
        return InvestigationReport.model_validate_json(item["payload_json"])

    def ping(self) -> bool:
        try:
            self.table.load()
            return True
        except (BotoCoreError, ClientError, Exception):
            return False
