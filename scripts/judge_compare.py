"""Compare deux juges LLM (LLM-as-a-judge) : Qwen generaliste contre Qwen specialise code.

    uv run python scripts/judge_compare.py                      # qwen2.5:14b vs qwen2.5-coder:14b
    uv run python scripts/judge_compare.py --models a b c       # autres juges Ollama
    uv run python scripts/judge_compare.py --rapport            # regenere le rapport seul
    uv run python scripts/judge_compare.py --jeu                # construit le jeu seulement

Demande de la reunion du 17/11. Le juge note les reponses avec RAGAS
(`scripts/ragas_golden.py`, dans son environnement isole). Pour qu'un juge puisse se tromper
dans les deux sens, le jeu de test contient :
  - les 24 vraies reponses du golden dataset (docs/eval/resultats.json) ;
  - pour chaque reponse juste qui contient un chiffre attendu, une copie ou ce chiffre est
    fausse de +37 % : une erreur que les metriques deterministes detectent a coup sur.
La verite terrain est le verdict des metriques deterministes du projet. Un bon juge signale
les reponses en echec (rappel) sans signaler les reponses justes (fausses alertes).

Le jeu contient les reponses de l'agent : il reste dans .agent_data/ (non versionne). Seul le
rapport agrege est publie : docs/eval/juges.md.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # nosec B404 - uv et le script RAGAS du depot, arguments fixes
import sys
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_data.eval import golden, metrics  # noqa: E402
from agent_data.numbers import _NUMBER  # noqa: E402
from agent_data.schemas import Artifact  # noqa: E402

RESULTS = ROOT / "docs/eval/resultats.json"
WORKDIR = ROOT / ".agent_data/juges"
REPORT = ROOT / "docs/eval/juges.md"
DEFAULT_MODELS = ("qwen2.5:14b", "qwen2.5-coder:14b")
ERROR_FACTOR = 1.37
ACCURACY_ALERT = 0.25  # answer_accuracy <= seuil : reponse jugee fausse
FAITHFULNESS_ALERT = 0.5  # faithfulness < seuil : reponse jugee non fidele


def _fmt_like(original: str, value: float) -> str:
    decimals = len(original.split(",")[-1]) if "," in original else 0
    if "." in original and "," not in original:
        decimals = len(original.split(".")[-1])
    text = f"{value:,.{decimals}f}".replace(",", " ").replace(".", ",")
    return text


def perturb(answer: str, case: golden.GoldenCase) -> str | None:
    """La reponse avec le premier chiffre attendu fausse de +37 %, ou None si aucun."""
    numeric = [f for f in case.facts if f.kind == "number"]
    for match in _NUMBER.finditer(answer):
        span = match.group(0)
        values = metrics.numbers_in(span)
        if not any(metrics.number_matches(f, values) for f in numeric):
            continue
        integer, decimals = match.group(2), match.group(3) or ""
        raw = (integer + decimals).replace(" ", "").replace(" ", "").replace(" ", "")
        value = float(raw.replace(",", "."))
        start, end = match.span(2)[0], match.span(3)[1] if decimals else match.span(2)[1]
        return answer[:start] + _fmt_like(integer + decimals, value * ERROR_FACTOR) + answer[end:]
    return None


def build_set(results: dict, cases: list[golden.GoldenCase]) -> dict:
    by_id = {c.id: c for c in cases}
    items = []
    for r in results["results"]:
        case = by_id[r["id"]]
        kept = [Artifact.model_validate(a) for a in r.get("kept", [])]
        items.append({**r, "variant": "originale"})
        if r["score"]["passed"] and r["answer"]:
            wrong = perturb(r["answer"], case)
            if wrong is None:
                continue
            score = metrics.score_case(case, wrong, kept)
            if not score.passed:
                items.append(
                    {**r, "id": f"{r['id']}~faux", "answer": wrong, "score": asdict(score),
                     "variant": "chiffre faussé"}
                )  # fmt: skip
    return {"meta": {**results["meta"], "jeu": "juges"}, "results": items}


def run_judge(model: str, path: Path) -> float:
    started = time.monotonic()
    subprocess.run(  # nosec B603 B607 - uv et un script du depot
        ["uv", "run", "scripts/ragas_golden.py", "--results", str(path), "--model", model],
        cwd=ROOT,
        check=True,
    )
    return time.monotonic() - started


def evaluate(data: dict) -> dict:
    """Rappel et fausses alertes de chaque note, contre le verdict deterministe."""
    out = {}
    for key, alert in (
        ("answer_accuracy", lambda v: v <= ACCURACY_ALERT),
        ("faithfulness", lambda v: v < FAITHFULNESS_ALERT),
    ):
        tp = fp = fn = tn = missing = 0
        for r in data["results"]:
            value = (r.get("ragas") or {}).get(key)
            if value is None:
                missing += 1
                continue
            failed, flagged = not r["score"]["passed"], alert(value)
            tp += failed and flagged
            fn += failed and not flagged
            fp += flagged and not failed
            tn += not failed and not flagged
        out[key] = {"detectes": tp, "manques": fn, "fausses_alertes": fp, "justes": tn,
                    "sans_note": missing}  # fmt: skip
    return out


def render(runs: dict[str, dict], langfuse: list[dict] | None = None) -> str:
    any_run = next(iter(runs.values()))
    n_fail = sum(1 for r in any_run["data"]["results"] if not r["score"]["passed"])
    n_ok = len(any_run["data"]["results"]) - n_fail
    lines = [
        "# LLM-as-a-judge : Qwen généraliste contre Qwen spécialisé code",
        "",
        f"> Généré par `scripts/judge_compare.py` le {date.today().isoformat()}. "
        "Verdict de référence : les métriques déterministes du golden dataset.",
        "",
        f"Jeu de test : {len(any_run['data']['results'])} réponses ({n_fail} en échec, "
        f"{n_ok} justes) : les 24 vraies réponses du golden dataset et, pour chaque réponse "
        f"juste qui contient un chiffre attendu, une copie où ce chiffre est faussé de "
        f"+{(ERROR_FACTOR - 1) * 100:.0f} %. Notes RAGAS 0.4.3, juge local via Ollama. Une "
        f"réponse est signalée si `answer_accuracy` ≤ {ACCURACY_ALERT} (concordance avec la "
        f"réponse de référence) ou `faithfulness` < {FAITHFULNESS_ALERT} (appui sur les "
        "résultats).",
        "",
        "| Juge | Note | Échecs détectés | Fausses alertes | Sans note | Durée |",
        "|---|---|---|---|---|---|",
    ]
    for model, run in runs.items():
        for key, s in run["scores"].items():
            lines.append(
                f"| `{model}` | `{key}` | {s['detectes']} / {s['detectes'] + s['manques']} | "
                f"{s['fausses_alertes']} / {s['fausses_alertes'] + s['justes']} | "
                f"{s['sans_note']} | {run['seconds'] / 60:.0f} min |"
            )
    for run in langfuse or []:
        for key, s in run["scores"].items():
            lines.append(
                f"| `{run['model']}` | Langfuse + LangChain `{key}` | "
                f"{s['detectes']} / {s['detectes'] + s['manques']} | "
                f"{s['fausses_alertes']} / {s['fausses_alertes'] + s['justes']} | "
                f"{s['sans_note']} | {run['seconds'] / 60:.0f} min |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS))
    parser.add_argument("--results", default=str(RESULTS))
    parser.add_argument("--rapport", action="store_true", help="Rapport seul, sans juger")
    parser.add_argument("--jeu", action="store_true", help="Construit le jeu de test seulement")
    args = parser.parse_args(argv)

    WORKDIR.mkdir(parents=True, exist_ok=True)
    jeu = WORKDIR / "jeu.json"
    if not args.rapport:
        base = build_set(json.loads(Path(args.results).read_text()),
                         golden.load(ROOT / "docs/eval/golden.json"))  # fmt: skip
        jeu.write_text(json.dumps(base, ensure_ascii=False, indent=2))
        if args.jeu:
            print(f"Jeu de test : {jeu} ({len(base['results'])} reponses)")
            return 0
    runs: dict[str, dict] = {}
    for model in args.models:
        path = WORKDIR / f"{model.replace(':', '_').replace('/', '_')}.json"
        timing = path.with_suffix(".seconds")
        if not args.rapport:
            path.write_text(jeu.read_text())
            timing.write_text(str(run_judge(model, path)))
        data = json.loads(path.read_text())
        runs[model] = {"data": data, "scores": evaluate(data),
                       "seconds": float(timing.read_text())}  # fmt: skip
    langfuse = [json.loads(p.read_text()) for p in sorted(WORKDIR.glob("langfuse-*.json"))]
    REPORT.write_text(render(runs, langfuse))
    print(f"Rapport : {REPORT}")
    for model, run in runs.items():
        print(model, json.dumps(run["scores"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
