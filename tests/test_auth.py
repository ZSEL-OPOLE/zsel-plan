"""Testy uwierzytelniania i autoryzacji (S-04): Bearer JWT, grupy, CORS, /metrics, iCal token."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import api.auth as auth  # noqa: E402
import api.main as main  # noqa: E402

ISSUER = "https://login.zsel.opole.pl/application/o/plan-lekcji/"
AUD = "plan-lekcji"

_PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)

SOLVE_BODY = {
    "days": ["pon", "wt"],
    "periods": [1, 2, 3],
    "rooms": {"S01": []},
    "requirements": [
        {"klasa": "1A", "przedmiot": "Mat", "nauczyciel": "Jan K", "godziny": 1}
    ],
    "max_seconds": 10,
}


@pytest.fixture()
def strict(monkeypatch):
    """Włącza uwierzytelnianie i podmienia pobieranie klucza (bez sieci)."""
    monkeypatch.delenv("PLAN_AUTH_DISABLED", raising=False)
    monkeypatch.setenv("PLAN_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("PLAN_OIDC_AUDIENCE", AUD)
    monkeypatch.setenv("PLAN_ADMIN_GROUPS", "super-admin,admin")
    monkeypatch.setattr(auth, "_get_signing_key", lambda token: _PRIVATE.public_key())
    return TestClient(main.app)


def _token(groups=("rola-nauczyciel",), key=_PRIVATE, alg="RS256", **over):
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUD,
        "sub": "u1",
        "iat": now,
        "exp": now + 300,
        "groups": list(groups),
    }
    claims.update(over)
    return jwt.encode(claims, key, algorithm=alg)


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


class TestAuthRequired:
    def test_solve_without_token_401(self, strict):
        assert strict.post("/api/plan/solve", json=SOLVE_BODY).status_code == 401

    def test_read_endpoints_without_token_401(self, strict):
        for path in (
            "/api/plan/klasy",
            "/api/plan/nauczyciele",
            "/api/plan/klasa/1A",
            "/api/plan/nauczyciel/Jan",
            "/api/plan/ical/all",
            "/api/plan/ical/klasa/1A",
            "/api/plan/ical/nauczyciel/Jan",
        ):
            assert strict.get(path).status_code == 401, path

    def test_health_stays_public(self, strict):
        assert strict.get("/health").status_code == 200

    def test_not_configured_fails_closed(self, strict, monkeypatch):
        monkeypatch.delenv("PLAN_OIDC_ISSUER")
        resp = strict.get("/api/plan/klasy", headers=_h(_token()))
        assert resp.status_code == 503


class TestTokenValidation:
    def test_expired_401(self, strict):
        tok = _token(exp=int(time.time()) - 10)
        assert strict.get("/api/plan/klasy", headers=_h(tok)).status_code == 401

    def test_wrong_audience_401(self, strict):
        tok = _token(aud="inny-klient")
        assert strict.get("/api/plan/klasy", headers=_h(tok)).status_code == 401

    def test_wrong_issuer_401(self, strict):
        tok = _token(iss="https://evil.example/")
        assert strict.get("/api/plan/klasy", headers=_h(tok)).status_code == 401

    def test_signed_with_other_key_401(self, strict):
        tok = _token(key=_OTHER)
        assert strict.get("/api/plan/klasy", headers=_h(tok)).status_code == 401

    def test_alg_none_401(self, strict):
        tok = jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUD,
                "exp": int(time.time()) + 300,
                "groups": ["admin"],
            },
            None,
            algorithm="none",
        )
        assert (
            strict.post("/api/plan/solve", json=SOLVE_BODY, headers=_h(tok)).status_code
            == 401
        )

    def test_hs256_confusion_401(self, strict):
        tok = jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUD,
                "exp": int(time.time()) + 300,
                "groups": ["admin"],
            },
            "tajny-klucz-testowy-min-32-znaki-aaaa",
            algorithm="HS256",
        )
        assert (
            strict.post("/api/plan/solve", json=SOLVE_BODY, headers=_h(tok)).status_code
            == 401
        )

    def test_missing_exp_401(self, strict):
        claims = {"iss": ISSUER, "aud": AUD, "groups": ["admin"]}
        tok = jwt.encode(claims, _PRIVATE, algorithm="RS256")
        assert strict.get("/api/plan/klasy", headers=_h(tok)).status_code == 401


class TestRoles:
    def test_teacher_can_read_not_solve(self, strict):
        tok = _token(groups=("rola-nauczyciel",))
        # odczyt: autoryzacja przechodzi (404 = brak załadowanego planu lub 200)
        assert strict.get("/api/plan/klasy", headers=_h(tok)).status_code in (200, 404)
        assert (
            strict.post("/api/plan/solve", json=SOLVE_BODY, headers=_h(tok)).status_code
            == 403
        )

    def test_admin_can_solve(self, strict):
        tok = _token(groups=("super-admin",))
        resp = strict.post("/api/plan/solve", json=SOLVE_BODY, headers=_h(tok))
        assert resp.status_code == 200, resp.text

    def test_no_groups_claim_cannot_solve(self, strict):
        tok = _token(groups=())
        assert (
            strict.post("/api/plan/solve", json=SOLVE_BODY, headers=_h(tok)).status_code
            == 403
        )

    def test_solver_busy_429(self, strict):
        tok = _token(groups=("admin",))
        assert main._solve_lock.acquire(blocking=False)
        try:
            resp = strict.post("/api/plan/solve", json=SOLVE_BODY, headers=_h(tok))
        finally:
            main._solve_lock.release()
        assert resp.status_code == 429


class TestIcalToken:
    def test_valid_ical_token_passes(self, strict, monkeypatch):
        monkeypatch.setenv("PLAN_ICAL_TOKEN", "t0ken-testowy")
        resp = strict.get("/api/plan/ical/all?token=t0ken-testowy")
        assert resp.status_code in (
            200,
            404,
        )  # 404 = plan niezaładowany; ważne: nie 401

    def test_wrong_ical_token_401(self, strict, monkeypatch):
        monkeypatch.setenv("PLAN_ICAL_TOKEN", "t0ken-testowy")
        assert strict.get("/api/plan/ical/all?token=zly").status_code == 401

    def test_ical_token_not_set_means_no_token_access(self, strict, monkeypatch):
        monkeypatch.delenv("PLAN_ICAL_TOKEN", raising=False)
        assert strict.get("/api/plan/ical/all?token=").status_code == 401


class TestMetricsAndCors:
    def test_metrics_direct_ok(self, strict):
        assert strict.get("/metrics").status_code == 200

    def test_metrics_via_proxy_forbidden(self, strict):
        resp = strict.get("/metrics", headers={"X-Forwarded-For": "1.2.3.4"})
        assert resp.status_code == 403
        resp = strict.get(
            "/metrics", headers={"X-Forwarded-Host": "plan.zsel.opole.pl"}
        )
        assert resp.status_code == 403

    def test_cors_not_wildcard(self, strict):
        resp = strict.get("/health", headers={"Origin": "https://evil.example"})
        assert resp.headers.get("access-control-allow-origin") != "*"
        assert resp.headers.get("access-control-allow-origin") is None


class TestSolveLimits:
    @pytest.mark.parametrize("sec", [0, 301, 100000])
    def test_max_seconds_bounds_422(self, sec):
        body = dict(SOLVE_BODY, max_seconds=sec)
        assert (
            TestClient(main.app).post("/api/plan/solve", json=body).status_code == 422
        )
