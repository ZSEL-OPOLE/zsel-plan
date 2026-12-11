"""Generuje dane startowe planu (data/szkola-seed.json) z seedu tozsamosci (klasy, ramowy plan godzin, liczebnosc kadry).

Minimalizacja danych (RODO): nauczyciele wystepuja WYLACZNIE jako pseudonimy `<przedmiot>-NN` (bez imion i nazwisk).
Powiazanie pseudonimu z kontem Authentik (np. do widoku "moj plan") robi administrator poza repo (PLAN_TEACHER_MAP).
Oddzialy 2026/27 (28) pochodza z gitops-infra/00-docs/KLASY-2026-27.md (plan Optivum, obowiazuje od 19.10.2026);
gdy plik nie jest podany, uzywane sa klasy z seedu tozsamosci (2025/26).
Uzycie: python scripts/generuj_seed.py [katalog-seed-tozsamosci] [KLASY-2026-27.md] > data/szkola-seed.json
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import yaml

SEED = (
    Path(sys.argv[1])
    if len(sys.argv) > 1
    else Path(__file__).parents[2] / "zsel-tozsamosc" / "seed"
)
klasy = yaml.safe_load((SEED / "klasy.yaml").read_text(encoding="utf-8"))
godz = yaml.safe_load((SEED / "plan-godzin.yaml").read_text(encoding="utf-8"))
kadra = yaml.safe_load((SEED / "kadra.yaml").read_text(encoding="utf-8"))

ZAWOD = {
    "mechatronik": "mechatronik",
    "elektryk": "elektryk",
    "automatyk": "automatyk",
    "programista": "programista",
    "teleinformatyk": "teleinformatyk",
    "informatyk": "informatyk",
}


def klasy_z_md(path: Path) -> dict:
    """Parsuje tabele `## Oddzialy 2026/27`: | Oddzial | `klasa-xx` | poziom | rocznik | typ | zawod | ..."""
    out = {"technikum": [], "branzowa_1st": [], "branzowa_2st": []}
    for line in path.read_text(encoding="utf-8").splitlines():
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(c) < 6 or not c[1].startswith("`klasa-"):
            continue
        cid = c[1].strip("`")[len("klasa-") :]
        zaw = [ZAWOD[w] for w in ZAWOD if w in c[5]]
        item = {"id": cid, "rok": int(c[2]), "zawod": zaw or ["elektryk"]}
        key = (
            "technikum"
            if cid.endswith("t")
            else "branzowa_1st"
            if cid.endswith("b")
            else "branzowa_2st"
        )
        out[key].append(item)
    return out


if len(sys.argv) > 2:
    klasy = {**klasy, **klasy_z_md(Path(sys.argv[2]))}

# sale per przedmiot (profil sal ZSEL); GENERAL = sale ogolne (zapas)
ROOM_MAP = {
    "pol": ["11", "12", "15"],
    "ang": ["17", "40", "45", "48"],
    "niem": ["41", "43", "53"],
    "mat": ["38", "49", "50", "51", "52"],
    "fiz": ["47"],
    "chem": ["46"],
    "biol": ["44"],
    "hist": ["22"],
    "geo": ["21"],
    "wos": ["22"],
    "rel": ["16"],
    "inf": ["9", "25", "28", "30", "31", "42"],
    "wf": ["g1", "g2", "g3", "g4"],
    "dor": ["5"],
    "edb": ["16"],
    "biz": ["39"],
    "ezdr": ["44"],
    "zaw_el": ["39", "e1", "e2"],
    "zaw_masz": ["8"],
    "zaw_elektron": ["e1", "e2"],
    "zaw_inf": ["9", "25", "28", "30", "31", "42"],
    "zaw_tele": ["26", "27"],
    "zaw_mech": ["8", "23"],
    "zaw_auto": ["23", "24"],
}
GENERAL = ["20", "19", "18", "14", "13", "10"]
rooms: dict[str, set[str]] = {}
for prz, rs in ROOM_MAP.items():
    for r in rs:
        rooms.setdefault(r, set()).add(prz)
for r in GENERAL:
    rooms.setdefault(r, set())


# kody przedmiotow zawodowych bez listy kadry dostaja pule syntetyczna (2 osoby)
def pool(subj: str) -> list[str]:
    n = (
        len(
            kadra["nauczyciele"].get(subj)
            or kadra.get("wspomagajaca", {}).get(subj)
            or []
        )
        or 2
    )
    return [f"{subj}-{i:02d}" for i in range(1, n + 1)]


load: collections.Counter = collections.Counter()
rr: collections.Counter = collections.Counter()


def pick(subj: str, hours: int, cap: int = 24) -> str:
    p = pool(subj)
    for _ in range(len(p)):
        t = p[rr[subj] % len(p)]
        rr[subj] += 1
        if load[t] + hours <= cap:
            load[t] += hours
            return t
    t = p[rr[subj] % len(p)]
    rr[subj] += 1
    load[t] += hours
    return t


req = []


def build(classes, ogkey, zawkey):
    for c in classes:
        rok = c["rok"]
        for subj, h in godz[ogkey].get(rok, {}).items():
            req.append(
                {
                    "klasa": c["id"],
                    "przedmiot": subj,
                    "nauczyciel": pick(subj, h),
                    "godziny": h,
                }
            )
        zh = godz[zawkey].get(rok, 0)
        zps: list[str] = []
        for z in c["zawod"]:
            zps += godz["zawod_przedmioty"].get(z, [])
        zps = list(dict.fromkeys(zps)) or ["zaw_el"]
        per = max(1, zh // len(zps))
        rem = zh - per * len(zps)
        for i, zp in enumerate(zps):
            hh = per + (1 if i < rem else 0)
            if hh:
                req.append(
                    {
                        "klasa": c["id"],
                        "przedmiot": zp,
                        "nauczyciel": pick(zp, hh),
                        "godziny": hh,
                    }
                )


build(klasy["technikum"], "ogolne", "zawodowe_h")
build(klasy["branzowa_1st"], "branzowa_ogolne", "branzowa_zawodowe_h")
build(klasy["branzowa_2st"], "branzowa_ogolne", "branzowa_zawodowe_h")

out = {
    "wersja": "2026-12-09",
    "opis": "Dane startowe planu lekcji ZSEL (ramowe godziny, pseudonimy nauczycieli, bez danych osobowych). Do weryfikacji z planem Optivum.",
    "days": ["pon", "wt", "sr", "czw", "pt"],
    "periods": list(range(1, 10)),
    "dzwonki": {  # numer lekcji -> [start, koniec]; zgodne z api/ical.py
        str(k): [v[0][:2] + ":" + v[0][2:], v[1][:2] + ":" + v[1][2:]]
        for k, v in __import__(
            "api.ical", fromlist=["PERIOD_TIMES"]
        ).PERIOD_TIMES.items()
    },
    "rooms": {r: sorted(s) for r, s in sorted(rooms.items())},
    "requirements": req,
    "teacher_unavail": [],
}
json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
print()
