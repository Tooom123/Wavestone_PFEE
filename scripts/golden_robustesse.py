"""Robustesse aux reformulations : la meme question, posee autrement, reussit-elle encore ?

    uv run python scripts/golden_robustesse.py                       # rapport depuis la collecte
    uv run python scripts/golden_robustesse.py --rejouer             # rejoue avec le code actuel

Deux passages identiques du golden dataset donnent le meme resultat (temperature 0,
docs/eval/stabilite.md) : ils ne disent rien de la sensibilite a la formulation. La collecte
du fine-tuning (`scripts/finetune_collect.py`) a fait poser chaque question realisable de
trois jeux sous une dizaine de formulations, notees avec les memes faits que l'originale. Ce
script en tire un indicateur : la part des reformulations reussies, par question, categorie
et jeu, a cote du resultat de la question originale.

`--rejouer` repose les memes reformulations avec le code actuel (reprise possible) : la
collecte a tourne sur une version anterieure de l'agent. Le rapport ne contient que des
identifiants, des comptes et des noms de faits, pas de reponse : il peut etre publie.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

COLLECTE = ROOT / ".agent_data/finetune/collecte.jsonl"
REJEU = ROOT / ".agent_data/robustesse-rejeu.jsonl"
GOLDEN_RESULTS = ROOT / "docs/eval/resultats.json"
REPORT = ROOT / "docs/eval/robustesse.md"
SENSITIVE = 0.7  # en dessous : question sensible a la formulation


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def summarize(rows: list[dict], original: dict[str, bool]) -> dict:
    """Comptes par question, categorie et jeu ; `original` : verdict de la question du golden."""
    by_case: dict[str, dict] = {}
    for r in rows:
        c = by_case.setdefault(
            r["case"],
            {"category": r["score"]["category"], "dataset": r["dataset"], "ok": 0, "n": 0,
             "missing": {}},
        )  # fmt: skip
        c["n"] += 1
        c["ok"] += bool(r["passed"])
        for fact in r["score"].get("missing", []):
            c["missing"][fact] = c["missing"].get(fact, 0) + 1
    for case_id, c in by_case.items():
        c["original"] = original.get(case_id)
        c["rate"] = c["ok"] / c["n"] if c["n"] else 0.0
    return by_case


def _group(by_case: dict, key: str) -> dict[str, tuple[int, int]]:
    out: dict[str, list[int]] = {}
    for c in by_case.values():
        acc = out.setdefault(c[key], [0, 0])
        acc[0] += c["ok"]
        acc[1] += c["n"]
    return {k: (v[0], v[1]) for k, v in out.items()}


def _pct(ok: int, n: int) -> str:
    return f"{ok}/{n} ({100 * ok / n:.0f} %)" if n else "—"


def render(sources: list[tuple[str, dict]]) -> str:
    lines = [
        "# Golden dataset : robustesse aux reformulations",
        "",
        f"> Généré par `scripts/golden_robustesse.py` le {date.today().isoformat()}. "
        "Ne pas modifier à la main.",
        "",
        "Chaque question réalisable de `telco_churn`, `superstore` et `bank_marketing` a été "
        "reformulée par le planificateur (même sens, mêmes chiffres), puis posée à l'agent et "
        "notée avec les faits attendus de la question d'origine. `personality`, "
        "`tgv_regularite` et les jeux dérivés n'en ont pas : ils sont réservés à l'évaluation "
        "du fine-tuning.",
        "",
        "| Passage | Reformulations réussies |",
        "|---|---|",
    ]
    for name, by_case in sources:
        ok = sum(c["ok"] for c in by_case.values())
        n = sum(c["n"] for c in by_case.values())
        lines.append(f"| {name} | **{_pct(ok, n)}** |")
    name, by_case = sources[-1]
    lines += ["", f"## Par catégorie ({name})", "", "| Catégorie | Réussies |", "|---|---|"]
    lines += [f"| {k} | {_pct(*v)} |" for k, v in _group(by_case, "category").items()]
    lines += ["", f"## Par jeu ({name})", "", "| Jeu | Réussies |", "|---|---|"]
    lines += [f"| {k} | {_pct(*v)} |" for k, v in _group(by_case, "dataset").items()]
    lines += [
        "",
        f"## Par question ({name})",
        "",
        f"Sensible : la question d'origine réussit, mais moins de {SENSITIVE:.0%} de ses "
        "reformulations.".replace("%", " %"),
        "",
        "| Question | Originale | Reformulations | Faits le plus souvent manquants |",
        "|---|---|---|---|",
    ]
    for case_id, c in sorted(by_case.items(), key=lambda kv: kv[1]["rate"]):
        original = {True: "✅", False: "❌", None: "—"}[c["original"]]
        flag = " · **sensible**" if c["original"] and c["rate"] < SENSITIVE else ""
        top = sorted(c["missing"].items(), key=lambda kv: -kv[1])[:2]
        missing = ", ".join(f"{fact} ({k})" for fact, k in top) or "—"
        lines.append(f"| `{case_id}` | {original} | {_pct(c['ok'], c['n'])}{flag} | {missing} |")
    return "\n".join(lines) + "\n"


def replay(source: Path, out: Path) -> None:
    """Repose les reformulations de `source` avec le code actuel, dans `out` (reprise possible)."""
    from finetune_collect import run_question

    from agent_data.config import get_settings
    from agent_data.eval import golden
    from agent_data.graph import Stage1

    cases = {c.id: c for c in golden.load(ROOT / "docs/eval/golden.json")}
    done = {r["question"] for r in _rows(out)}
    stage1 = Stage1(settings=get_settings())
    stage1.cache = None
    todo = [r for r in _rows(source) if r["question"] not in done and r["case"] in cases]
    for n, r in enumerate(todo, 1):
        case = cases[r["case"]]
        csv = next(iter(sorted((ROOT / "data" / case.dataset).glob("*.csv"))))
        row = run_question(stage1, case, r["question"], csv)
        with out.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"[{n}/{len(todo)}] {'ok' if row['passed'] else 'KO'} {case.id}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collecte", default=str(COLLECTE))
    parser.add_argument("--rejeu", default=str(REJEU))
    parser.add_argument("--golden", default=str(GOLDEN_RESULTS), help="Resultats du golden")
    parser.add_argument("--rejouer", action="store_true", help="Rejoue avec le code actuel")
    parser.add_argument("--out", default=str(REPORT))
    args = parser.parse_args(argv)

    if args.rejouer:
        replay(Path(args.collecte), Path(args.rejeu))
    results = json.loads(Path(args.golden).read_text())["results"]
    original = {r["id"]: r["score"]["passed"] for r in results}
    sources = [("Collecte (agent de la nuit du 01/12)",
                summarize(_rows(Path(args.collecte)), original))]  # fmt: skip
    rejeu = _rows(Path(args.rejeu))
    if rejeu:
        sources.append(("Rejeu avec le code actuel", summarize(rejeu, original)))
    Path(args.out).write_text(render(sources))
    print(f"Rapport : {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
