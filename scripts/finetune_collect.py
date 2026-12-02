"""Collecte des exemples de fine-tuning : paraphrases du golden dataset, verifiees.

    uv run python scripts/finetune_collect.py                     # 10 reformulations, ~2 h 30
    uv run python scripts/finetune_collect.py --variantes 2 --max 4   # essai court
    uv run python scripts/finetune_collect.py --stats             # bilan, sans run

Chaque question realisable du golden dataset est reformulee par le planificateur (meme sens,
memes chiffres) ; l'agent repond a chaque reformulation ; seule une reponse dont les metriques
du golden dataset valident les faits attendus est gardee, avec son plan et son code. La verite
terrain ne change pas avec la formulation : la verification est gratuite.

Decoupage contre la fuite vers l'evaluation (docs/fine-tuning.md) : on ne collecte que sur
`telco_churn`, `superstore` et `bank_marketing` ; `personality` et `tgv_regularite` restent
reserves a l'evaluation.

Reprise : les reformulations deja traitees (.agent_data/finetune/collecte.jsonl) sont sautees,
la collecte peut etre interrompue et relancee. `scripts/finetune_data.py` lit ce fichier.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_data.config import get_settings  # noqa: E402
from agent_data.eval import golden, metrics  # noqa: E402
from agent_data.graph import RunTrace, Stage1  # noqa: E402
from agent_data.rendering import synthesize  # noqa: E402
from agent_data.sandbox import docker_available  # noqa: E402

OUT = ROOT / ".agent_data/finetune/collecte.jsonl"
TRAIN_DATASETS = ("telco_churn", "superstore", "bank_marketing")

PROMPT = """Reformule la question suivante de {n} facons differentes, comme un decideur \
pourrait la poser. Meme sens, meme indicateur, memes groupes, memes annees et memes chiffres ; \
change le vocabulaire et la tournure. Une reformulation par ligne, sans numero ni commentaire.

Question : {question}"""


def _digits(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def paraphrases(client, question: str, n: int) -> list[str]:  # noqa: ANN001 - LLMClient
    """Les reformulations proposees, sans doublon et aux memes chiffres que la question."""
    reply = client.complete(PROMPT.format(n=n, question=question))
    out: list[str] = []
    for line in reply.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip().strip('"«» ')
        fresh = len(line) > 15 and line not in out and line != question
        if fresh and _digits(line) == _digits(question):
            out.append(line)
    return out[:n]


def _done() -> set[str]:
    if not OUT.exists():
        return set()
    return {json.loads(line)["question"] for line in OUT.read_text().splitlines() if line}


def run_question(stage1: Stage1, case: golden.GoldenCase, question: str, csv: Path) -> dict:
    """Fait repondre l'agent a une formulation de la question et la note avec les faits du cas."""
    started, trace = time.monotonic(), RunTrace()
    answer, state, error = "", None, ""
    try:
        state = stage1.run(question, [csv], approve_plan=lambda _: True, trace=trace)
        if state.plan is not None and state.plan.answerable:
            answer = synthesize(
                state.plan, state.artifacts, client=stage1.clients["synthesis"],
                trace=trace, verifier=stage1.clients["critic"],
            )  # fmt: skip
    except Exception as exc:  # noqa: BLE001 - une reformulation en echec est ignoree
        error = f"{type(exc).__name__}: {exc}"
    score = metrics.score_case(case, answer, state.artifacts if state else [])
    return {
        "case": case.id,
        "dataset": case.dataset,
        "question": question,
        "passed": score.passed and not error,
        "score": asdict(score),
        "seconds": round(time.monotonic() - started, 1),
        "iterations": state.iteration if state else 0,
        "plan": state.plan.model_dump(mode="json") if state and state.plan else None,
        "code": (state.code or "") if state else "",
        "error": error,
    }


def stats() -> int:
    rows = [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.exists() else []
    kept = [r for r in rows if r["passed"]]
    print(f"{len(rows)} reformulation(s) traitee(s), {len(kept)} gardee(s) pour l'entrainement")
    by_case: dict[str, list[int]] = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r["passed"])
    for case, marks in sorted(by_case.items()):
        print(f"  {case:22} {sum(marks)}/{len(marks)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variantes", type=int, default=10, help="Reformulations par question")
    parser.add_argument("--max", type=int, default=0, help="Nombre de questions (0 : toutes)")
    parser.add_argument("--stats", action="store_true")
    args = parser.parse_args(argv)
    if args.stats:
        return stats()
    if not docker_available():
        print("Docker est indisponible : la collecte exige le sandbox.", file=sys.stderr)
        return 1

    cases = [
        c
        for c in golden.load(ROOT / "docs/eval/golden.json")
        if c.dataset in TRAIN_DATASETS and not any(f.kind == "abstain" for f in c.facts)
    ]
    if args.max:
        cases = cases[: args.max]
    stage1 = Stage1(settings=get_settings())
    stage1.cache = None  # chaque reformulation est traitee de zero
    done = _done()
    OUT.parent.mkdir(parents=True, exist_ok=True)

    for n, case in enumerate(cases, 1):
        csv = next(iter(sorted((ROOT / "data" / case.dataset).glob("*.csv"))), None)
        if csv is None:
            continue
        variants = paraphrases(stage1.clients["planner"], case.question, args.variantes)
        print(f"\n[{n}/{len(cases)}] {case.id} : {len(variants)} reformulation(s)", flush=True)
        for question in variants:
            if question in done:
                continue
            row = run_question(stage1, case, question, csv)
            with OUT.open("a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            mark = "ok " if row["passed"] else "KO "
            print(f"    [{mark}] {row['seconds']:.0f}s — {question}", flush=True)
    return stats()


if __name__ == "__main__":
    raise SystemExit(main())
