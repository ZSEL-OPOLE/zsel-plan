"""Uwierzytelnianie i autoryzacja API planu lekcji (Authentik OIDC, Bearer JWT).

Konfiguracja przez zmienne srodowiskowe (czytane przy kazdym zadaniu, wiec latwe do testow):

  PLAN_OIDC_ISSUER      issuer Authentik, np. https://login.zsel.opole.pl/application/o/plan-lekcji/
  PLAN_OIDC_AUDIENCE    dozwolone `aud` (client_id), po przecinku
  PLAN_JWKS_URL         adres JWKS (domyslnie <issuer>jwks/)
  PLAN_ADMIN_GROUPS     grupy z prawem do POST /api/plan/solve (domyslnie: super-admin,dyrekcja,admin)
  PLAN_VIEW_GROUPS      grupy z prawem do odczytu planu (domyslnie: super-admin,dyrekcja,admin,rola-nauczyciel,
                        rola-uczen); zalogowany bez tych grup dostaje 403 z komunikatem po polsku
  PLAN_TRUST_AUTHENTIK_HEADERS  "1" = gdy brak Bearer, akceptuj naglowki X-authentik-* z forward-auth Traefika
                        (TYLKO za middleware oauth2-auth i z NetworkPolicy wpuszczajaca wylacznie Traefika)
  PLAN_ICAL_TOKEN       opcjonalny staly token dla subskrypcji iCal (?token=...), bo kalendarze
                        (Nextcloud, Google) nie wysylaja naglowka Authorization
  PLAN_AUTH_DISABLED    "1" wylacza uwierzytelnianie (TYLKO dev/testy; zapisuje ostrzezenie w logu)

Domyslnie system jest zamkniety (fail-closed): bez konfiguracji issuera chronione endpointy
zwracaja 503, a nie dane.
"""

from __future__ import annotations

import hmac
import logging
import os
from functools import lru_cache
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

log = logging.getLogger("plan.auth")

# Tylko algorytmy asymetryczne. Nigdy HS*/none (pomylka algorytmu = podrobiony token).
ALGORITHMS = ["RS256", "ES256"]
DEFAULT_ADMIN_GROUPS = "super-admin,dyrekcja,admin"
DEFAULT_VIEW_GROUPS = "super-admin,dyrekcja,admin,rola-nauczyciel,rola-uczen"

_bearer = HTTPBearer(auto_error=False)


def _csv(name: str, default: str = "") -> list[str]:
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


def auth_disabled() -> bool:
    return os.environ.get("PLAN_AUTH_DISABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


@lru_cache(maxsize=4)
def _jwk_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=10)


def _get_signing_key(token: str) -> Any:
    """Klucz publiczny z JWKS pasujacy do `kid` tokenu (wydzielone, by testy mogly je podmienic)."""
    issuer = os.environ.get("PLAN_OIDC_ISSUER", "")
    url = os.environ.get("PLAN_JWKS_URL") or (issuer.rstrip("/") + "/jwks/")
    return _jwk_client(url).get_signing_key_from_jwt(token).key


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def decode_token(token: str) -> dict:
    issuer = os.environ.get("PLAN_OIDC_ISSUER", "")
    audience = _csv("PLAN_OIDC_AUDIENCE")
    if not issuer or not audience:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Uwierzytelnianie nie jest skonfigurowane",
        )
    try:
        key = _get_signing_key(token)
        return jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience=audience,
            issuer=issuer,
            options={"require": ["exp", "iss", "aud"]},
        )
    except jwt.PyJWKClientConnectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serwis uwierzytelniania tymczasowo niedostepny",
        ) from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Nieprawidlowy lub wygasly token") from exc


Creds = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def _groups(user: dict) -> set[str]:
    groups = user.get("groups") or []
    if isinstance(groups, str):
        groups = [groups]
    return set(groups)


def trust_headers() -> bool:
    return os.environ.get("PLAN_TRUST_AUTHENTIK_HEADERS", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _user_from_forward_auth(request: Request) -> dict | None:
    """Uzytkownik z naglowkow forward-auth Authentik (grupy rozdzielone `|`); None gdy brak."""
    username = request.headers.get("x-authentik-username")
    if not username:
        return None
    raw = request.headers.get("x-authentik-groups", "")
    return {
        "sub": request.headers.get("x-authentik-uid") or username,
        "preferred_username": username,
        "groups": [g.strip() for g in raw.split("|") if g.strip()],
        "via": "forward-auth",
    }


def current_user(request: Request, creds: Creds) -> dict:
    """Wymaga zalogowania i grupy z PLAN_VIEW_GROUPS (Bearer JWT albo forward-auth Authentik)."""
    if auth_disabled():
        log.warning("PLAN_AUTH_DISABLED=1: uwierzytelnianie wylaczone")
        return {"sub": "dev", "groups": _csv("PLAN_ADMIN_GROUPS", DEFAULT_ADMIN_GROUPS)}
    if creds is not None and creds.scheme.lower() == "bearer":
        user = decode_token(creds.credentials)
    elif trust_headers() and (fwd := _user_from_forward_auth(request)):
        user = fwd
    else:
        raise _unauthorized("Wymagane uwierzytelnienie (Authorization: Bearer)")
    if not _groups(user) & set(_csv("PLAN_VIEW_GROUPS", DEFAULT_VIEW_GROUPS)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Brak dostępu do planu lekcji: Twoje konto nie należy do grupy nauczycieli, "
            "uczniów ani dyrekcji. Napisz do administratora IT szkoły.",
        )
    return user


def admin_user(user: Annotated[dict, Depends(current_user)]) -> dict:
    """Wymaga grupy admina (PLAN_ADMIN_GROUPS) w claimie `groups`."""
    if not _groups(user) & set(_csv("PLAN_ADMIN_GROUPS", DEFAULT_ADMIN_GROUPS)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Wymagana rola administratora"
        )
    return user


def user_or_ical_token(
    request: Request,
    creds: Creds,
    token: Annotated[str | None, Query(include_in_schema=False)] = None,
) -> dict:
    """Subskrypcje iCal: stały token w URL (PLAN_ICAL_TOKEN) albo normalny Bearer."""
    expected = os.environ.get("PLAN_ICAL_TOKEN", "")
    if expected and token and hmac.compare_digest(token, expected):
        return {"sub": "ical-token", "groups": []}
    return current_user(request, creds)
