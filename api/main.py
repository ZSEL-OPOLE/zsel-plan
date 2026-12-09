"""Plan lekcji ZSEL — FastAPI (OR-Tools CP-SAT solver + iCal export)."""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from prometheus_fastapi_instrumentator import Instrumentator

# Upewnij się, że solver jest w PYTHONPATH
sys.path.insert(0, str(Path(__file__).parent.parent))
from api.auth import (
    DEFAULT_ADMIN_GROUPS,
    _csv,
    _groups,
    admin_user,
    current_user,
    user_or_ical_token,
)
from api.ical import build_ical
from api.models import LessonOut, SolveRequest, SolveResponse
from api.seed import load_seed, load_starter_plan
from api.ui import UI_HTML
from solver.solver import Instance
from solver.solver import solve as _solve

app = FastAPI(
    title="ZSEL Plan Lekcji API",
    description="OR-Tools CP-SAT solver dla tygodniowego planu lekcji + iCal export do Nextcloud Calendar",
    version="1.0.0",
    # /docs i /openapi.json domyslnie wylaczone (S-04); wlaczane tylko PLAN_DOCS_ENABLED=1 (dev),
    # obslugiwane nizej wlasnymi trasami, by flaga byla czytana przy zadaniu.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# CORS tylko dla wlasnych hostow (S-04); nadpisanie: PLAN_CORS_ORIGINS (po przecinku).
_DEFAULT_CORS = (
    "https://tb.zsel.opole.pl,https://plan.zsel.opole.pl,https://portal.zsel.opole.pl"
)
CORS_ORIGINS = [
    o.strip()
    for o in os.environ.get("PLAN_CORS_ORIGINS", _DEFAULT_CORS).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
    allow_credentials=False,
)


def _docs_enabled() -> bool:
    return os.environ.get("PLAN_DOCS_ENABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


@app.middleware("http")
async def _metrics_only_internal(request: Request, call_next):
    """/metrics tylko dla scrape z klastra: zapytanie przez proxy (Traefik dodaje X-Forwarded-*) -> 403."""
    if request.url.path == "/metrics" and any(
        h in request.headers
        for h in ("x-forwarded-for", "x-forwarded-host", "x-real-ip")
    ):
        return Response("Forbidden", status_code=403)
    return await call_next(request)


@app.get("/openapi.json", include_in_schema=False)
def openapi_json() -> Response:
    if not _docs_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    return Response(content=json.dumps(app.openapi()), media_type="application/json")


@app.get("/docs", include_in_schema=False)
def swagger_docs() -> Response:
    if not _docs_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    return get_swagger_ui_html(openapi_url="/openapi.json", title=app.title)


Instrumentator().instrument(app).expose(
    app, endpoint="/metrics", include_in_schema=False
)

# In-memory cache ostatniego wygenerowanego planu (produkacja: persistent store)
_last_plan: list[LessonOut] | None = None
_last_days: list[str] = []

# Tylko jedno rownoczesne liczenie solvera (CPU-ciezkie; ochrona przed DoS)
_solve_lock = threading.Semaphore(1)

# Plan startowy (data/plan-startowy.json): API odpowiada danymi od razu po wdrozeniu, bez recznego /solve.
_starter = load_starter_plan()
if _starter:
    _last_plan, _last_days = _starter


@app.get("/", include_in_schema=False)
def ui() -> Response:
    """Prosty interfejs po polsku (dane pobiera z /api/plan/* na sesji uzytkownika)."""
    return Response(content=UI_HTML, media_type="text/html; charset=utf-8")


@app.get("/api/plan/me")
def me(user: Annotated[dict, Depends(current_user)]) -> dict:
    """Kim jestem i co mi wolno (do interfejsu)."""
    g = _groups(user)
    is_admin = bool(g & set(_csv("PLAN_ADMIN_GROUPS", DEFAULT_ADMIN_GROUPS)))
    return {
        "uzytkownik": user.get("preferred_username") or user.get("sub"),
        "grupy": sorted(g),
        "rola": "administrator planu" if is_admin else "podgląd planu",
        "moze_edytowac": is_admin,
        "plan_zaladowany": _last_plan is not None,
    }


@app.get("/api/plan/info")
def info(_user: Annotated[dict, Depends(current_user)]) -> dict:
    """Metadane danych startowych: wersja, liczba klas/nauczycieli/sal, dzwonki."""
    s = load_seed()
    return {
        "wersja_seedu": s["wersja"],
        "opis": s["opis"],
        "klasy": len({r["klasa"] for r in s["requirements"]}),
        "nauczyciele": len({r["nauczyciel"] for r in s["requirements"]}),
        "sale": len(s["rooms"]),
        "dzwonki": s["dzwonki"],
        "lekcji_w_planie": len(_last_plan or []),
    }


@app.post("/api/plan/reset-startowy")
def reset_startowy(_admin: Annotated[dict, Depends(admin_user)]) -> dict:
    """Przywraca plan startowy z pliku (administrator); nie uruchamia solvera."""
    global _last_plan, _last_days
    st = load_starter_plan()
    if not st:
        raise HTTPException(status_code=404, detail="Brak pliku planu startowego.")
    _last_plan, _last_days = st
    return {"status": "przywrócono", "lekcji": len(_last_plan)}


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "plan_loaded": _last_plan is not None}


@app.post("/api/plan/solve", response_model=SolveResponse)
def solve_plan(
    req: SolveRequest, _admin: Annotated[dict, Depends(admin_user)]
) -> SolveResponse:
    """Wygeneruj plan lekcji z podanych wymagań (tylko administrator)."""
    if not _solve_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=429, detail="Solver jest zajety, sprobuj za chwile."
        )
    try:
        return _solve_locked(req)
    finally:
        _solve_lock.release()


def _solve_locked(req: SolveRequest) -> SolveResponse:
    global _last_plan, _last_days

    rooms_sets = {sala: set(prz) for sala, prz in req.rooms.items()}
    requirements = [
        (r.klasa, r.przedmiot, r.nauczyciel, r.godziny) for r in req.requirements
    ]
    unavail: dict[str, set[tuple[str, int]]] = {}
    for u in req.teacher_unavail:
        unavail[u.nauczyciel] = {(d, p) for d, p in u.sloty}

    inst = Instance(
        days=req.days,
        periods=req.periods,
        rooms=rooms_sets,
        requirements=requirements,
        teacher_unavail=unavail,
    )

    result = _solve(inst, max_seconds=req.max_seconds)

    if result.status not in ("OPTIMAL", "FEASIBLE"):
        raise HTTPException(
            status_code=422,
            detail=f"Solver zwrócił status: {result.status}. "
            "Sprawdź czy wymagania są wykonalne (liczba godzin, sale, dostępność).",
        )

    lekcje: list[LessonOut] = []
    for (klasa, day_idx, okres), (
        przedmiot,
        nauczyciel,
        sala,
    ) in result.timetable.items():
        lekcje.append(
            LessonOut(
                klasa=klasa,
                dzien=req.days[day_idx],
                dzien_idx=day_idx,
                okres=okres,
                przedmiot=przedmiot,
                nauczyciel=nauczyciel,
                sala=sala,
            )
        )

    _last_plan = lekcje
    _last_days = req.days

    return SolveResponse(status=result.status, gaps=result.gaps, lekcje=lekcje)


@app.get("/api/plan/klasy")
def list_klasy(_user: Annotated[dict, Depends(current_user)]) -> list[str]:
    """Zwróć listę klas z załadowanego planu."""
    if not _last_plan:
        raise HTTPException(
            status_code=404,
            detail="Brak załadowanego planu. Najpierw POST /api/plan/solve",
        )
    return sorted({lesson.klasa for lesson in _last_plan})


@app.get("/api/plan/nauczyciele")
def list_nauczyciele(_user: Annotated[dict, Depends(current_user)]) -> list[str]:
    """Zwróć listę nauczycieli z załadowanego planu."""
    if not _last_plan:
        raise HTTPException(
            status_code=404,
            detail="Brak załadowanego planu. Najpierw POST /api/plan/solve",
        )
    return sorted({lesson.nauczyciel for lesson in _last_plan})


@app.get("/api/plan/klasa/{klasa}")
def get_plan_klasa(
    klasa: str, _user: Annotated[dict, Depends(current_user)]
) -> list[LessonOut]:
    """Pobierz plan tygodniowy dla klasy."""
    if not _last_plan:
        raise HTTPException(status_code=404, detail="Brak załadowanego planu.")
    result = [lesson for lesson in _last_plan if lesson.klasa == klasa]
    if not result:
        raise HTTPException(
            status_code=404, detail=f"Klasa '{klasa}' nie istnieje w planie."
        )
    return sorted(result, key=lambda lesson: (lesson.dzien_idx, lesson.okres))


@app.get("/api/plan/nauczyciel/{nauczyciel}")
def get_plan_nauczyciel(
    nauczyciel: str, _user: Annotated[dict, Depends(current_user)]
) -> list[LessonOut]:
    """Pobierz plan tygodniowy dla nauczyciela."""
    if not _last_plan:
        raise HTTPException(status_code=404, detail="Brak załadowanego planu.")
    result = [lesson for lesson in _last_plan if lesson.nauczyciel == nauczyciel]
    if not result:
        raise HTTPException(
            status_code=404, detail=f"Nauczyciel '{nauczyciel}' nie istnieje w planie."
        )
    return sorted(result, key=lambda lesson: (lesson.dzien_idx, lesson.okres))


@app.get("/api/plan/ical/klasa/{klasa}")
def ical_klasa(
    klasa: str,
    _user: Annotated[dict, Depends(user_or_ical_token)],
    rok_start: Annotated[
        str | None,
        Query(description="Pierwszy poniedziałek roku szkolnego, format YYYY-MM-DD"),
    ] = None,
) -> Response:
    """
    Pobierz plan klasy jako iCal (do importu w Nextcloud Calendar, Google Calendar itp.).
    URL możesz subskrybować w Nextcloud Calendar jako 'zewnętrzny kalendarz'.
    """
    if not _last_plan:
        raise HTTPException(status_code=404, detail="Brak załadowanego planu.")

    lekcje_raw = [lesson.model_dump() for lesson in _last_plan]
    start_date = date.fromisoformat(rok_start) if rok_start else None
    cal = build_ical(
        lekcje_raw, filter_by=klasa, filter_field="klasa", school_year_start=start_date
    )

    return Response(
        content=cal,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="plan-{klasa}.ics"'},
    )


@app.get("/api/plan/ical/nauczyciel/{nauczyciel}")
def ical_nauczyciel(
    nauczyciel: str,
    _user: Annotated[dict, Depends(user_or_ical_token)],
    rok_start: Annotated[
        str | None,
        Query(description="Pierwszy poniedziałek roku szkolnego, format YYYY-MM-DD"),
    ] = None,
) -> Response:
    """Pobierz plan nauczyciela jako iCal."""
    if not _last_plan:
        raise HTTPException(status_code=404, detail="Brak załadowanego planu.")

    lekcje_raw = [lesson.model_dump() for lesson in _last_plan]
    start_date = date.fromisoformat(rok_start) if rok_start else None
    cal = build_ical(
        lekcje_raw,
        filter_by=nauczyciel,
        filter_field="nauczyciel",
        school_year_start=start_date,
    )

    return Response(
        content=cal,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="plan-{nauczyciel}.ics"'
        },
    )


@app.get("/api/plan/ical/all")
def ical_all(
    _user: Annotated[dict, Depends(user_or_ical_token)],
    rok_start: Annotated[str | None, Query()] = None,
) -> Response:
    """Pobierz pełny plan szkoły jako iCal."""
    if not _last_plan:
        raise HTTPException(status_code=404, detail="Brak załadowanego planu.")

    lekcje_raw = [lesson.model_dump() for lesson in _last_plan]
    start_date = date.fromisoformat(rok_start) if rok_start else None
    cal = build_ical(lekcje_raw, school_year_start=start_date)

    return Response(
        content=cal,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="plan-szkola.ics"'},
    )
