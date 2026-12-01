"""Mesure le cache des reponses et la reutilisation de code sur des questions du golden dataset.

    uv run python scripts/cache_bench.py            # ~15 min : 9 runs complets
    uv run python scripts/cache_bench.py --rapport  # regenere docs/cache-mesures.md seul

Demande de la reunion du 17/11 (cache, reutilisation de code). Trois paires de questions
proches sur le meme fichier : la premiere (« source ») est une question du golden dataset,
traitee et mise en cache ; la seconde (« cible ») reprend les mots de la source mais demande un
autre calcul, dont les faits attendus sont ceux d'une autre question du golden. La cible est
traitee deux fois, sans puis avec le code valide de la source en exemple, et chaque reponse est
notee par les metriques du golden dataset. Pour chaque source, on pose aussi :
  - la meme question, en casse et ponctuation differentes : reponse exacte attendue ;
  - une reformulation : reponse similaire attendue, apres confirmation du LLM ;
  - la cible elle-meme : elle ne doit **pas** etre servie par le cache (autre calcul).

Le cache de mesure est un fichier a part (.agent_data/cache_bench.sqlite), vide au depart.
Une seule mesure par cas : les durees varient d'un run a l'autre (LLM, GPU).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_data.cache import AnswerCache  # noqa: E402
from agent_data.config import ROLES, get_settings  # noqa: E402
from agent_data.eval import golden, metrics  # noqa: E402
from agent_data.graph import RunTrace, Stage1  # noqa: E402
from agent_data.pipeline import analyze  # noqa: E402
from agent_data.sandbox import docker_available  # noqa: E402

CACHE = ROOT / ".agent_data/cache_bench.sqlite"
RAW = ROOT / ".agent_data/cache_bench.json"
REPORT = ROOT / "docs/cache-mesures.md"

#: (source, reformulation de la source, cible, question du golden dont la cible reprend les faits
#: attendus). La cible est proche de la source par les mots, mais demande un autre calcul.
PAIRS = [
    ("cmp_contrat", "Selon le type de contrat, le taux de résiliation est-il différent ?",
     "Le taux de résiliation varie-t-il selon le moyen de paiement ? Lequel est le plus élevé ?",
     "cls_paiement"),
    ("tmp_ca_annuel",
     "De 2009 à 2012, comment le chiffre d'affaires a-t-il évolué d'une année sur l'autre ?",
     "Comment le profit a-t-il évolué d'une année à l'autre de 2011 à 2012 ?", "tmp_profit"),
    ("cls_region", "Quelle est la région qui réalise le plus de ventes ?",
     "Quel segment de clientèle réalise le plus de ventes ?", "cmp_segment"),
]  # fmt: skip


def _csv(dataset: str) -> Path:
    return next(iter(sorted((ROOT / "data" / dataset).glob("*.csv"))))


def _run(stage1: Stage1, question: str, csv: Path, case: golden.GoldenCase | None) -> dict:
    trace = RunTrace()
    events: list[dict] = []
    trace.listener = events.append
    started = time.monotonic()
    report, state = analyze(question, [csv], stage1=stage1, trace=trace)
    seconds = time.monotonic() - started
    cache = next((e for e in events if e.get("kind") == "cache"), None)
    reuse = next((e for e in events if e.get("kind") == "code_reuse"), None)
    out = {
        "question": question,
        "seconds": round(seconds, 1),
        "iterations": state.iteration,
        "cache": cache and {"match": cache["match"], "question": cache["question"]},
        "code_reuse": reuse and reuse["question"],
        "guardrails": [g["name"] for g in trace.guardrails],
    }
    if case is not None:
        score = metrics.score_case(case, report.synthesis, state.artifacts)
        out["score"] = asdict(score)
    return out


def _log(label: str, run: dict) -> None:
    served = run["cache"]["match"] if run["cache"] else "run complet"
    print(f"   {label} : {run['seconds']} s, {served}, {_passed(run)}", flush=True)


def bench() -> dict:
    settings = get_settings()
    cases = {c.id: c for c in golden.load(ROOT / "docs/eval/golden.json")}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.unlink(missing_ok=True)

    # Sans cache : la cible traitee de zero (reference de comparaison).
    cold = Stage1(settings=settings)
    cold.cache = None
    warm = Stage1(settings=settings)
    warm.cache = AnswerCache(CACHE, {role: settings.model_for(role) for role in ROLES})

    rows = []
    for source_id, paraphrase, target_question, target_id in PAIRS:
        source, target = cases[source_id], cases[target_id]
        csv = _csv(source.dataset)
        print(f"\n== {source_id} -> {target_id}", flush=True)
        row = {"source": source_id, "target": target_id}
        row["sans_reutilisation"] = _run(cold, target_question, csv, target)
        _log("cible sans reutilisation", row["sans_reutilisation"])
        row["source_run"] = _run(warm, source.question, csv, source)
        _log("source", row["source_run"])
        repeat = source.question.upper().rstrip(" ?") + "."
        row["meme_question"] = _run(warm, repeat, csv, source)
        _log("meme question", row["meme_question"])
        row["reformulation"] = _run(warm, paraphrase, csv, source)
        _log("reformulation", row["reformulation"])
        row["avec_reutilisation"] = _run(warm, target_question, csv, target)
        _log("cible avec reutilisation", row["avec_reutilisation"])
        rows.append(row)
    return {
        "meta": {
            "date": date.today().isoformat(),
            "models": ", ".join(f"{r} = {settings.model_for(r)}" for r in ROLES),
        },
        "pairs": rows,
    }


def _passed(run: dict) -> str:
    score = run.get("score")
    return "—" if score is None else ("✅" if score["passed"] else "❌")


def _served(run: dict) -> str:
    if run["cache"]:
        return run["cache"]["match"]
    if "chiffre_signale" in run["guardrails"] or "plafond_iterations" in run["guardrails"]:
        return "non (run complet) ; pas mis en cache : chiffre à vérifier ou essais épuisés"
    return "non (run complet)"


def render(data: dict) -> str:
    lines = [
        "# Cache : mesures",
        "",
        f"> Généré par `scripts/cache_bench.py` le {data['meta']['date']} "
        f"({data['meta']['models']}). Une mesure par cas : les durées varient d'un run à "
        "l'autre. Démarche : `docs/cache.md`.",
        "",
        "## 1. Réponses servies par le cache",
        "",
        "| Question posée | Servie par le cache ? | Durée | Réponse juste |",
        "|---|---|---|---|",
    ]
    for row in data["pairs"]:
        src = row["source_run"]
        lines.append(f"| `{row['source']}` (premier passage) | {_served(src)} | "
                     f"{src['seconds']:.0f} s | {_passed(src)} |")  # fmt: skip
        for key, label in (("meme_question", "même question, casse et ponctuation changées"),
                           ("reformulation", "reformulation")):  # fmt: skip
            run = row[key]
            lines.append(f"| `{row['source']}`, {label} : « {run['question']} » | "
                         f"{_served(run)} | {run['seconds']:.1f} s | {_passed(run)} |")  # fmt: skip
        run = row["avec_reutilisation"]
        lines.append(f"| Proche de `{row['source']}`, autre calcul : « {run['question']} » | "
                     f"{_served(run)} | {run['seconds']:.0f} s | {_passed(run)} |")  # fmt: skip
    lines += [
        "",
        "## 2. Réutilisation du code d'une question proche",
        "",
        "La cible est traitée sans cache, puis avec le code validé de la source en exemple.",
        "",
        "| Cible (faits de) ; source du code | Sans réutilisation | Avec réutilisation |",
        "|---|---|---|",
    ]
    for row in data["pairs"]:
        a, b = row["sans_reutilisation"], row["avec_reutilisation"]
        cell = lambda r: f"{r['seconds']:.0f} s, {r['iterations']} essai(s), {_passed(r)}"  # noqa: E731
        reused = "" if b["code_reuse"] else " (code non repris)"
        head = f"« {a['question']} » (`{row['target']}`) ; `{row['source']}`"
        lines.append(f"| {head} | {cell(a)} | {cell(b)}{reused} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rapport", action="store_true")
    args = parser.parse_args(argv)
    if not args.rapport:
        if not docker_available():
            print("Docker est indisponible : la mesure exige le sandbox.", file=sys.stderr)
            return 1
        RAW.write_text(json.dumps(bench(), ensure_ascii=False, indent=2))
    REPORT.write_text(render(json.loads(RAW.read_text())))
    print(f"Rapport : {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
