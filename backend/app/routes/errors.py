from fastapi import HTTPException, status

from app.database.cosmos import is_cosmos_unavailable


def server_error(error: Exception, detail: str) -> HTTPException:
    """503 se Cosmos non è disponibile, così il client sa che può riprovare; altrimenti 500."""
    if is_cosmos_unavailable(error):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database non disponibile, riprova tra poco.",
        )
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)
