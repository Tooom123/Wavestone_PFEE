"""Compare deux passages du golden dataset : quelles questions changent de verdict ?

    uv run python scripts/run_golden.py                                    # passage 1
    uv run python scripts/run_golden.py --out .agent_data/golden-passage2  # passage 2
    uv run python scripts/golden_stability.py docs/eval/resultats.json \\
        .agent_data/golden-passage2.json                                   # -> stabilite.md

La generation de code varie d'un run a l'autre (docs/eval/README.md, limites) : un score sur
un seul passage peut tenir de la chance. Une question est « stable » si elle a le meme verdict
aux deux passages ; « fragile » sinon. Le rapport ne contient que des identifiants, des
verdicts et des durees, pas de reponse : il peut etre publie.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "docs/eval/stabilite.md"


def compare(first: dict, second: dict) -> dict:
    a = {r["id"]: r for r in first["results"]}
    b = {r["id"]: r for r in second["results"]}
    rows = []
    for case_id in a:
        if case_id not in b:
            continue
        ra, rb = a[case_id], b[case_id]
        rows.append(
            {
                "id": case_id,
                "category": ra["category"],
                "first": ra["score"]["passed"],
                "second": rb["score"]["passed"],
                "missing": sorted(set(ra["score"]["missing"]) | set(rb["score"]["missing"])),
                "seconds": (ra["seconds"] + rb["seconds"]) / 2,
            }
        )
    return {
        "rows": rows,
        "first": sum(r["first"] for r in rows),
        "second": sum(r["second"] for r in rows),
        "both": sum(r["first"] and r["second"] for r in rows),
        "never": sum(not r["first"] and not r["second"] for r in rows),
        "total": len(rows),
    }


def render(result: dict, meta: dict) -> str:
    fragile = [r for r in result["rows"] if r["first"] != r["second"]]
    failing = [r for r in result["rows"] if not r["first"] and not r["second"]]
    total = result["total"]
    lines = [
        "# Golden dataset : stabilité sur deux passages",
        "",
        f"> Généré par `scripts/golden_stability.py` le {date.today().isoformat()} "
        f"({meta.get('models', '')}). Ne pas modifier à la main.",
        "",
        "| | Questions |",
        "|---|---|",
        f"| Réussies au passage 1 | {result['first']}/{total} |",
        f"| Réussies au passage 2 | {result['second']}/{total} |",
        f"| Réussies aux deux passages (score prudent) | **{result['both']}/{total}** |",
        f"| Échouées aux deux passages | {result['never']}/{total} |",
        f"| Fragiles (verdict différent d'un passage à l'autre) | {len(fragile)}/{total} |",
        "",
        "## Par catégorie (réussies aux deux passages)",
        "",
        "| Catégorie | Stables et réussies | Fragiles | Échouées deux fois |",
        "|---|---|---|---|",
    ]
    categories: dict[str, list[dict]] = {}
    for r in result["rows"]:
        categories.setdefault(r["category"], []).append(r)
    for name, rows in categories.items():
        both = sum(r["first"] and r["second"] for r in rows)
        flip = sum(r["first"] != r["second"] for r in rows)
        never = sum(not r["first"] and not r["second"] for r in rows)
        lines.append(f"| {name} | {both}/{len(rows)} | {flip} | {never} |")
    for title, items in (("Questions fragiles", fragile), ("Échecs constants", failing)):
        if not items:
            continue
        lines += ["", f"## {title}", "", "| Question | Passage 1 | Passage 2 | Faits manquants |",
                  "|---|---|---|---|"]  # fmt: skip
        for r in items:
            mark = lambda ok: "✅" if ok else "❌"  # noqa: E731
            missing = ", ".join(r["missing"]) or "—"
            lines.append(f"| `{r['id']}` | {mark(r['first'])} | {mark(r['second'])} | {missing} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first")
    parser.add_argument("second")
    parser.add_argument("--out", default=str(REPORT))
    args = parser.parse_args(argv)
    first = json.loads(Path(args.first).read_text())
    second = json.loads(Path(args.second).read_text())
    result = compare(first, second)
    Path(args.out).write_text(render(result, first.get("meta", {})))
    print(
        f"Passage 1 : {result['first']}/{result['total']}, passage 2 : {result['second']}, "
        f"stables et reussies : {result['both']} ; rapport : {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
