from typing import Generic, Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T")

SortOrder = Literal["asc", "desc"]

# Limiti di pagina comuni alle liste paginate
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
# I token di Cosmos per query cross-partition con ORDER BY possono superare il kilobyte
MAX_CONTINUATION_TOKEN_LENGTH = 8192


class Page(BaseModel, Generic[T]):
    """Una pagina di risultati.

    continuationToken è opaco: il client lo ripassa così com'è per la pagina successiva.
    null significa che non ci sono altre pagine.
    """

    items: list[T]
    continuationToken: str | None
