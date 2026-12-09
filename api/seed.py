"""Dane startowe planu: seed szkoly (data/szkola-seed.json) i gotowy plan startowy (data/plan-startowy.json).

Dzieki temu po wdrozeniu /api/plan/* odpowiada od razu danymi — bez recznego POST /solve i bez kreatora.
Zmienne: PLAN_SEED_PATH, PLAN_STARTOWY_PATH (domyslnie katalog data/ obok pakietu api).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from api.models import LessonOut, RequirementIn, SolveRequest

DATA = Path(__file__).resolve().parent.parent / "data"


def seed_path() -> Path:
    return Path(os.environ.get("PLAN_SEED_PATH", DATA / "szkola-seed.json"))


def plan_path() -> Path:
    return Path(os.environ.get("PLAN_STARTOWY_PATH", DATA / "plan-startowy.json"))


def load_seed() -> dict:
    return json.loads(seed_path().read_text(encoding="utf-8"))


def seed_to_request(seed: dict | None = None, max_seconds: int = 240) -> SolveRequest:
    s = seed or load_seed()
    return SolveRequest(
        days=s["days"],
        periods=s["periods"],
        rooms=s["rooms"],
        requirements=[RequirementIn(**r) for r in s["requirements"]],
        teacher_unavail=s.get("teacher_unavail", []),
        max_seconds=max_seconds,
    )


def load_starter_plan() -> tuple[list[LessonOut], list[str]] | None:
    """Wczytuje plan startowy; None gdy brak pliku lub jest uszkodzony (API startuje wtedy bez planu)."""
    p = plan_path()
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return [LessonOut(**x) for x in d["lekcje"]], list(d["days"])
    except (ValueError, KeyError, TypeError):
        return None
