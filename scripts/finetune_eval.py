"""Note le code genere par le modele de base et par le modele entraine (QLoRA).

    uv run python scripts/finetune_eval.py      # apres scripts/finetune_qlora.py (3B, 7B et/ou 14B)
    uv run python scripts/finetune_eval.py --ollama ""   # sans le modele de production

Chaque code est execute dans le sandbox de l'agent (Docker, sans reseau) sur le jeu de la
question, et ses resultats sont compares aux faits attendus du golden dataset : c'est le
`context_recall` des metriques, sans synthese ni boucle de correction (un seul essai). Les
questions viennent de jeux jamais vus a l'entrainement (personality, tgv_regularite).

Rapport agrege, publiable : docs/fine-tuning-resultats.md. Le code genere reste dans
.agent_data/ (il peut citer des valeurs des donnees).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_data.config import get_settings  # noqa: E402
from agent_data.eval import golden, metrics  # noqa: E402
from agent_data.executor.executor import ensure_imports, widen_rates  # noqa: E402
from agent_data.llm.parsing import ParseError, extract_python  # noqa: E402
from agent_data.sandbox import DockerSandbox, MountedDataset  # noqa: E402

WORK = ROOT / ".agent_data/finetune"
REPORT = ROOT / "docs/fine-tuning-resultats.md"


def score(generation: dict, case: golden.GoldenCase, sandbox: DockerSandbox) -> dict:
    files = golden.dataset_files(ROOT / "data", case.dataset)
    try:
        # Memes corrections deterministes que l'agent en production (imports oublies, decimales
        # des taux) : sans elles, le 14B perdait 6 questions sur un `import pandas` oublie.
        code = widen_rates(ensure_imports(extract_python(generation["reply"])))
    except ParseError:
        return {"ran": False, "recall": 0.0, "error": "pas de code"}
    result = sandbox.run(code, datasets=[MountedDataset(p.stem, p) for p in files])
    text, numbers = metrics.artifacts_content(result.artifacts)
    best = 0.0
    for facts in case.fact_sets:
        checked = [f for f in facts if f.kind in ("number", "label")]
        if checked:
            found = sum(metrics.fact_in(f, text, numbers) for f in checked)
            best = max(best, found / len(checked))
    return {"ran": result.ok, "recall": best, "error": "" if result.ok else result.stderr[-200:]}


RUNS = {"3B": WORK / "qlora", "7B": WORK / "qlora-7b", "14B": WORK / "qlora-14b"}


def generate_ollama(model: str, prompts: list[dict]) -> list[dict]:
    """Le code du modele de production (sans entrainement), au meme decodage glouton."""
    from agent_data.config import Settings
    from agent_data.llm import OllamaClient

    client = OllamaClient(Settings(llm_temperature=0.0), model=model)
    out = []
    for p in prompts:
        system, user = p["messages"][0]["content"], p["messages"][1]["content"]
        started = time.monotonic()
        out.append({"id": p["id"], "dataset": p["dataset"],
                    "reply": client.complete(user, system=system),
                    "seconds": round(time.monotonic() - started, 1)})  # fmt: skip
        print(f"  {model} {p['id']} ({out[-1]['seconds']} s)", flush=True)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama", default="qwen2.5-coder:14b",
                        help="Modele de production a comparer (vide : aucun)")  # fmt: skip
    args = parser.parse_args(argv)

    cases = {c.id: c for c in golden.load(ROOT / "docs/eval/golden.json")}
    sandbox = DockerSandbox(get_settings())
    columns: list[tuple[str, list[dict]]] = []
    trained: dict[str, dict] = {}
    for size, run in RUNS.items():
        path = run / "generations.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        trained[size] = data
        columns += [(f"{size} de base", data["base"]), (f"{size} + QLoRA", data["adapte"])]
    if args.ollama:
        cache = WORK / f"ollama-{args.ollama.replace(':', '-')}.json"
        if cache.exists():
            reference = json.loads(cache.read_text())
        else:
            prompts = [
                json.loads(line) for line in (WORK / "evaluation.jsonl").read_text().splitlines()
            ]
            reference = generate_ollama(args.ollama, prompts)
            cache.write_text(json.dumps(reference, ensure_ascii=False, indent=2))
        columns.append((f"{args.ollama} (production)", reference))

    scores: dict[str, list[dict]] = {}
    for label, generations in columns:
        scores[label] = []
        for g in generations:
            s = score(g, cases[g["id"]], sandbox) | {"id": g["id"]}
            scores[label].append(s)
            print(f"{label:28} {g['id']:22} {s['recall']:.0%} {'ok' if s['ran'] else 'erreur'}",
                  flush=True)  # fmt: skip
    (WORK / "scores.json").write_text(json.dumps(scores, ensure_ascii=False, indent=2))
    REPORT.write_text(render(trained, scores))
    print(f"Rapport : {REPORT}")
    return 0


def render(trained: dict[str, dict], scores: dict[str, list[dict]]) -> str:
    lines = [
        "# Fine-tuning : entraînements QLoRA",
        "",
        f"> Généré par `scripts/finetune_eval.py` le {date.today().isoformat()}. Démarche : "
        "[`fine-tuning.md`](fine-tuning.md).",
        "",
        "## Entraînements",
        "",
        "| | " + " | ".join(trained) + " |",
        "|---|" + "---|" * len(trained),
    ]
    rows = [
        ("Modèle de base", lambda d: f"`{d['model']}` (4 bits)"),
        ("Exemples (code validé, jeux d'entraînement)", lambda d: str(d["train"]["examples"])),
        ("Époques", lambda d: str(d["train"]["epochs"])),
        ("Longueur des exemples (tokens)",
         lambda d: f"{d['train']['tokens_mean']} en moyenne, {d['train']['tokens_max']} au plus"),
        ("Durée (RTX 4070 SUPER)", lambda d: f"{d['train']['seconds'] / 60:.1f} min"),
        ("Mémoire GPU au pic", lambda d: f"{d['train']['peak_vram_gb']} Go"),
        ("Perte (début → fin)",
         lambda d: f"{d['train']['loss_first']:.3f} → {d['train']['loss_last']:.3f}"),
    ]  # fmt: skip
    for name, cell in rows:
        lines.append(f"| {name} | " + " | ".join(cell(d) for d in trained.values()) + " |")
    first = next(iter(scores.values()), [])
    n = len(first)
    lines += [
        "",
        "## Évaluation sur des jeux jamais vus à l'entraînement",
        "",
        f"{n} questions du golden dataset sur `personality` et `tgv_regularite`. Même plan, même "
        "prompt, un seul essai par modèle (sans boucle de correction ni indice d'erreur). Le code "
        "reçoit les mêmes corrections automatiques que dans l'agent (imports oubliés, décimales "
        "des taux), puis il est exécuté dans le sandbox ; on compte les faits attendus présents "
        "dans ses résultats.",
        "",
        "| Modèle | Code exécuté sans erreur | Tous les faits trouvés | Part moyenne des faits |",
        "|---|---|---|---|",
    ]
    for label, rows_ in scores.items():
        ran = sum(r["ran"] for r in rows_)
        complete = sum(r["recall"] == 1.0 for r in rows_)
        mean = sum(r["recall"] for r in rows_) / n if n else 0.0
        lines.append(f"| {label} | {ran}/{n} | {complete}/{n} | {mean:.0%} |")
    labels = list(scores)
    lines += ["", "| Question | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for i, case in enumerate(first):
        cells = []
        for label in labels:
            r = scores[label][i]
            cells.append(f"{r['recall']:.0%}" + ("" if r["ran"] else " (erreur)"))
        lines.append(f"| `{case['id']}` | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
