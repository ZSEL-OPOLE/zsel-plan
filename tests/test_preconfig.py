"""Testy preconfigu: seed szkoly, plan startowy (bez kolizji), role z grup, naglowki forward-auth, UI po polsku."""

from __future__ import annotations

import collections

import pytest
from fastapi.testclient import TestClient

from api import main
from api.seed import load_seed, load_starter_plan, seed_to_request


def test_seed_bez_danych_osobowych():
    s = load_seed()
    assert len({r["klasa"] for r in s["requirements"]}) >= 20
    for r in s["requirements"]:
        # pseudonim <przedmiot>-NN, nigdy imie i nazwisko
        assert r["nauczyciel"].rsplit("-", 1)[-1].isdigit(), r["nauczyciel"]
    assert seed_to_request(s).periods == list(range(1, 10))


def test_plan_startowy_kompletny_i_bez_kolizji():
    st = load_starter_plan()
    assert st is not None, (
        "brak data/plan-startowy.json (python scripts/generuj_plan_startowy.py)"
    )
    lekcje, _dni = st
    need = sum(r["godziny"] for r in load_seed()["requirements"])
    assert len(lekcje) == need
    for pole in ("klasa", "nauczyciel", "sala"):
        c = collections.Counter((getattr(x, pole), x.dzien, x.okres) for x in lekcje)
        assert max(c.values()) == 1, f"kolizja: {pole}"


@pytest.fixture(autouse=True)
def _plan_startowy():
    """Inne testy nadpisuja globalny plan w pamieci; wracamy do startowego."""
    main._last_plan, main._last_days = load_starter_plan()


@pytest.fixture()
def strict(monkeypatch):
    monkeypatch.delenv("PLAN_AUTH_DISABLED", raising=False)
    monkeypatch.setenv(
        "PLAN_OIDC_ISSUER", "https://login.zsel.opole.pl/application/o/plan-lekcji/"
    )
    monkeypatch.setenv("PLAN_OIDC_AUDIENCE", "plan-lekcji")
    return TestClient(main.app)


def _fwd(groups, user="jkowalski"):
    return {"X-authentik-username": user, "X-authentik-groups": groups}


def test_naglowki_forward_auth_ignorowane_domyslnie(strict):
    assert strict.get("/api/plan/klasy", headers=_fwd("super-admin")).status_code == 401


def test_role_z_grup_forward_auth(strict, monkeypatch):
    monkeypatch.setenv("PLAN_TRUST_AUTHENTIK_HEADERS", "1")
    r = strict.get("/api/plan/me", headers=_fwd("authentik Admins|rola-uczen"))
    assert r.status_code == 200 and r.json()["moze_edytowac"] is False
    r = strict.get("/api/plan/me", headers=_fwd("dyrekcja"))
    assert r.json()["moze_edytowac"] is True
    r = strict.get("/api/plan/klasy", headers=_fwd("rola-nauczyciel"))
    assert r.status_code == 200 and len(r.json()) >= 20
    # pracownik / brak grup: 403 z komunikatem po polsku
    for g in ("rola-pracownik", ""):
        r = strict.get("/api/plan/klasy", headers=_fwd(g))
        assert r.status_code == 403 and "Brak dostępu" in r.json()["detail"]
    # uczen nie uruchamia solvera
    r = strict.post(
        "/api/plan/solve",
        json={"rooms": {}, "requirements": []},
        headers=_fwd("rola-uczen"),
    )
    assert r.status_code == 403


def test_ui_po_polsku_i_info(strict, monkeypatch):
    monkeypatch.setenv("PLAN_TRUST_AUTHENTIK_HEADERS", "1")
    assert "Plan lekcji" in strict.get("/").text
    i = strict.get("/api/plan/info", headers=_fwd("rola-nauczyciel")).json()
    assert i["klasy"] >= 20 and i["lekcji_w_planie"] > 0
