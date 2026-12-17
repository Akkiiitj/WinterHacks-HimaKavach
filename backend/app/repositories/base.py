from abc import ABC, abstractmethod
from app.models.investigation import InvestigationReport


class InvestigationRepository(ABC):
    """Persistence contract for WinterGuard investigations."""

    @abstractmethod
    def save(self, report: InvestigationReport) -> None:
        raise NotImplementedError

    @abstractmethod
    def get(self, investigation_id: str) -> InvestigationReport | None:
        raise NotImplementedError

    @abstractmethod
    def ping(self) -> bool:
        raise NotImplementedError
