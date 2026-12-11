"""Liczy plan startowy solverem CP-SAT z data/szkola-seed.json i zapisuje data/plan-startowy.json.
Uzycie: PYTHONPATH=. python scripts/generuj_plan_startowy.py [sekundy]   (domyslnie 240)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from api.seed import load_seed, plan_path, seed_to_request
from solver.solver import Instance, solve

sec = int(sys.argv[1]) if len(sys.argv) > 1 else 240
seed = load_seed()
req = seed_to_request(seed, sec)
inst = Instance(
    days=req.days,
    periods=req.periods,
    rooms={k: set(v) for k, v in req.rooms.items()},
    requirements=[
        (r.klasa, r.przedmiot, r.nauczyciel, r.godziny) for r in req.requirements
    ],
    teacher_unavail={},
)
res = solve(inst, max_seconds=sec)
print(
    "status:",
    res.status,
    "okienka:",
    res.gaps,
    "lekcji:",
    len(res.timetable),
    file=sys.stderr,
)
if res.status not in ("OPTIMAL", "FEASIBLE"):
    sys.exit(1)
lekcje = [
    {
        "klasa": k,
        "dzien": req.days[d],
        "dzien_idx": d,
        "okres": p,
        "przedmiot": pr,
        "nauczyciel": n,
        "sala": s,
    }
    for (k, d, p), (pr, n, s) in sorted(res.timetable.items())
]
Path(plan_path()).write_text(
    json.dumps(
        {
            "wersja": seed["wersja"],
            "status": res.status,
            "okienka": res.gaps,
            "days": req.days,
            "lekcje": lekcje,
        },
        ensure_ascii=False,
        indent=0,
    )
    + "\n",
    encoding="utf-8",
)
