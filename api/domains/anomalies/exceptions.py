from fastapi import status
from fastapi.exceptions import HTTPException


class AnomalyDetectionUnavailable(HTTPException):
    """Anomaly detection is off for the platform, so for Organizations it does not exist."""

    def __init__(self) -> None:
        super().__init__(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")


class AnomalyNotFound(HTTPException):
    """No such flagged item for this Agent."""

    def __init__(self) -> None:
        super().__init__(status_code=status.HTTP_404_NOT_FOUND, detail="Flagged activity not found.")


class AnomalyAlreadyReviewed(HTTPException):
    """Someone already acknowledged or resolved it; their review stands."""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=detail)


class QuarantineNotReleasable(HTTPException):
    """The Agent isn't quarantined, or the critical activity that stopped it is unresolved."""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=detail)
