"""Identità anonima del browser: id casuale firmato dal server in un cookie, senza login."""
import hashlib
import hmac
from typing import Annotated
from uuid import uuid4

from fastapi import Cookie, Depends, Response

from app.core.config import COOKIE_SECURE, USER_ID_SECRET

# Senza una chiave robusta il backend non parte
if len(USER_ID_SECRET) < 32:
    raise ValueError("USER_ID_SECRET mancante o troppo corta: servono almeno 32 caratteri casuali")

USER_COOKIE = "streetsignal_user"
USER_COOKIE_MAX_AGE = 365 * 24 * 3600


def _sign(user_id: str) -> str:
    signature = hmac.new(USER_ID_SECRET.encode(), user_id.encode(), hashlib.sha256).hexdigest()
    return f"{user_id}.{signature}"


def get_user_id(cookie: Annotated[str | None, Cookie(alias=USER_COOKIE)] = None) -> str | None:
    """Id del browser, oppure None se il cookie manca o la firma non è valida."""
    if not cookie:
        return None
    user_id = cookie.partition(".")[0]
    return user_id if hmac.compare_digest(cookie.encode(), _sign(user_id).encode()) else None


def get_or_create_user_id(
    response: Response, user_id: Annotated[str | None, Depends(get_user_id)]
) -> str:
    """Id del browser; se manca o non è valido ne assegna uno nuovo e lo salva nel cookie."""
    if user_id is None:
        user_id = uuid4().hex
        response.set_cookie(
            USER_COOKIE,
            _sign(user_id),
            max_age=USER_COOKIE_MAX_AGE,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
        )
    return user_id


# None per chi non ha ancora un'identità: nessuna segnalazione risulta sua
CurrentUserId = Annotated[str | None, Depends(get_user_id)]
NewOrCurrentUserId = Annotated[str, Depends(get_or_create_user_id)]
