"""Exporte les analyses reussies en exemples de fine-tuning du generateur de code (JSONL).

    uv run python scripts/finetune_data.py                 # -> .agent_data/finetune/coder.jsonl
    uv run python scripts/finetune_data.py --stats         # volume disponible, sans ecrire
    uv run python scripts/finetune_data.py --evaluation    # prompts des questions reservees

Chaque exemple reproduit exactement l'appel du generateur de code dans l'agent : le prompt
systeme et le prompt construits par `executor.build_prompt` (plan, profil, chemins, contrat
d'artefacts), et en reponse le code **valide** (accepte par la critique, et juste au golden
dataset quand la question en fait partie). Format « messages » (system / user / assistant),
lu tel quel par les outils de fine-tuning courants (TRL, Unsloth, Axolotl).

Sources, sans doublon de question :
  - `docs/eval/resultats.json` : les questions du golden dataset **reussies** ;
  - `.agent_data/finetune/collecte.jsonl` : les reformulations du golden dataset reussies
    (`scripts/finetune_collect.py`), la source principale ;
  - le cache des reponses (`CACHE_PATH`) : les analyses acceptees en usage reel.

Le fichier contient du code et des profils (noms de colonnes, statistiques), pas de lignes de
donnees ; il reste neanmoins dans .agent_data/ (non versionne). Voir docs/fine-tuning.md.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_data.config import get_settings  # noqa: E402
from agent_data.executor.executor import SYSTEM_PROMPT, build_prompt  # noqa: E402
from agent_data.profiling import profile_csv  # noqa: E402
from agent_data.sandbox import MountedDataset  # noqa: E402
from agent_data.schemas import AnalysisPlan  # noqa: E402

OUT = ROOT / ".agent_data/finetune/coder.jsonl"
COLLECTE = ROOT / ".agent_data/finetune/collecte.jsonl"
#: `personality` et `tgv_regularite` restent reserves a l'evaluation (docs/fine-tuning.md).
TRAIN_DATASETS = ("telco_churn", "superstore", "bank_marketing")
EVAL_DATASETS = ("personality", "tgv_regularite")
EVAL_OUT = ROOT / ".agent_data/finetune/evaluation.jsonl"


def _csv(dataset: str) -> Path | None:
    return next(iter(sorted((ROOT / "data" / dataset).glob("*.csv"))), None)


def example(plan: AnalysisPlan, csv: Path, code: str) -> dict:
    dataset = MountedDataset(csv.stem, csv)
    prompt = build_prompt(plan, [profile_csv(csv, name=csv.stem)], [dataset])
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": f"```python\n{code.strip()}\n```"},
        ]
    }


def from_golden(path: Path) -> list[tuple[str, AnalysisPlan, Path, str]]:
    if not path.exists():
        return []
    golden = {c["id"]: c for c in json.loads((ROOT / "docs/eval/golden.json").read_text())}
    out = []
    for r in json.loads(path.read_text())["results"]:
        dataset = golden[r["id"]]["dataset"] if r["id"] in golden else ""
        csv = _csv(dataset) if dataset in TRAIN_DATASETS else None
        if r["score"]["passed"] and r.get("plan") and r.get("code") and csv:
            plan = AnalysisPlan.model_validate(r["plan"])
            if plan.answerable:
                out.append((r["question"], plan, csv, r["code"]))
    return out


def from_collecte(path: Path) -> list[tuple[str, AnalysisPlan, Path, str]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        r = json.loads(line)
        csv = _csv(r["dataset"]) if r["dataset"] in TRAIN_DATASETS else None
        if r["passed"] and r.get("plan") and r.get("code") and csv:
            out.append((r["question"], AnalysisPlan.model_validate(r["plan"]), csv, r["code"]))
    return out


def from_cache(path: Path) -> list[tuple[str, AnalysisPlan, Path, str]]:
    """Le cache ne garde que l'empreinte des fichiers : on retrouve le CSV par le plan."""
    if not path.exists():
        return []
    datasets = {p.stem: p for p in (ROOT / "data").glob("*/*.csv")}
    out = []
    with sqlite3.connect(path) as db:
        for question, plan_json, code in db.execute("SELECT question, plan, code FROM answers"):
            plan = AnalysisPlan.model_validate(json.loads(plan_json))
            columns = {c for s in plan.steps for c in s.columns}
            csv = next(
                (
                    p
                    for p in datasets.values()
                    if p.parent.name in TRAIN_DATASETS
                    and columns
                    and columns <= set(p.read_text(errors="ignore").split("\n", 1)[0].split(","))
                ),
                None,
            )
            if code and csv is not None:
                out.append((question, plan, csv, code))
    return out


def evaluation_prompts(path: Path) -> list[dict]:
    """Les prompts du generateur pour les questions des jeux reserves a l'evaluation.

    Le plan vient du dernier passage du golden dataset : on compare deux generateurs de code
    sur le meme plan, sans que le planificateur n'introduise de variation.
    """
    golden = {c["id"]: c for c in json.loads((ROOT / "docs/eval/golden.json").read_text())}
    out = []
    for r in json.loads(path.read_text())["results"]:
        case = golden.get(r["id"])
        if not case or case["dataset"] not in EVAL_DATASETS or not r.get("plan"):
            continue
        plan = AnalysisPlan.model_validate(r["plan"])
        csv = _csv(case["dataset"])
        if plan.answerable and csv is not None:
            messages = example(plan, csv, "")["messages"][:2]
            out.append({"id": r["id"], "dataset": case["dataset"], "messages": messages})
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", default=str(ROOT / "docs/eval/resultats.json"))
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--evaluation", action="store_true", help="Prompts des jeux reserves")
    args = parser.parse_args(argv)
    if args.evaluation:
        prompts = evaluation_prompts(Path(args.results))
        EVAL_OUT.parent.mkdir(parents=True, exist_ok=True)
        EVAL_OUT.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in prompts))
        print(f"{len(prompts)} prompt(s) d'evaluation : {EVAL_OUT}")
        return 0

    cache = get_settings().cache_path
    golden, collected = from_golden(Path(args.results)), from_collecte(COLLECTE)
    cached = from_cache(ROOT / cache) if cache else []
    seen: set[str] = set()
    rows = []
    for question, plan, csv, code in golden + collected + cached:
        if question in seen:
            continue
        seen.add(question)
        rows.append(example(plan, csv, code))
    print(
        f"{len(rows)} exemple(s) : {len(golden)} du golden dataset, "
        f"{len(collected)} des reformulations, {len(cached)} du cache"
    )
    if args.stats or not rows:
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"Ecrit : {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
