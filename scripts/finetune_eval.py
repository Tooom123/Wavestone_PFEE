"""Note le code genere par le modele de base et par le modele entraine (QLoRA).

    uv run python scripts/finetune_eval.py      # apres scripts/finetune_qlora.py

Chaque code est execute dans le sandbox de l'agent (Docker, sans reseau) sur le jeu de la
question, et ses resultats sont compares aux faits attendus du golden dataset : c'est le
`context_recall` des metriques, sans synthese ni boucle de correction (un seul essai). Les
questions viennent de jeux jamais vus a l'entrainement (personality, tgv_regularite).

Rapport agrege, publiable : docs/fine-tuning-resultats.md. Le code genere reste dans
.agent_data/ (il peut citer des valeurs des donnees).
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from agent_data.config import get_settings  # noqa: E402
from agent_data.eval import golden, metrics  # noqa: E402
from agent_data.llm.parsing import ParseError, extract_python  # noqa: E402
from agent_data.sandbox import DockerSandbox, MountedDataset  # noqa: E402

RUN = ROOT / ".agent_data/finetune/qlora"
REPORT = ROOT / "docs/fine-tuning-resultats.md"


def score(generation: dict, case: golden.GoldenCase, sandbox: DockerSandbox) -> dict:
    files = golden.dataset_files(ROOT / "data", case.dataset)
    try:
        code = extract_python(generation["reply"])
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


def main() -> int:
    data = json.loads((RUN / "generations.json").read_text())
    cases = {c.id: c for c in golden.load(ROOT / "docs/eval/golden.json")}
    sandbox = DockerSandbox(get_settings())
    rows = []
    for base, tuned in zip(data["base"], data["adapte"], strict=True):
        case = cases[base["id"]]
        a, b = score(base, case, sandbox), score(tuned, case, sandbox)
        rows.append({"id": case.id, "dataset": case.dataset, "base": a, "adapte": b})
        status = lambda s: f"{s['recall']:.0%} ({'ok' if s['ran'] else 'erreur'})"  # noqa: E731
        print(f"{case.id:22} base {status(a)} | adapte {status(b)}", flush=True)
    (RUN / "scores.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))
    REPORT.write_text(render(data, rows))
    print(f"Rapport : {REPORT}")
    return 0


def render(data: dict, rows: list[dict]) -> str:
    train = data["train"]
    n = len(rows)

    def summary(key: str) -> tuple[int, int, float]:
        ran = sum(r[key]["ran"] for r in rows)
        complete = sum(r[key]["recall"] == 1.0 for r in rows)
        mean = sum(r[key]["recall"] for r in rows) / n if n else 0.0
        return ran, complete, mean

    lines = [
        "# Fine-tuning : premier entraînement QLoRA",
        "",
        f"> Généré par `scripts/finetune_eval.py` le {date.today().isoformat()}. Démarche : "
        "[`fine-tuning.md`](fine-tuning.md).",
        "",
        "## Entraînement",
        "",
        "| | |",
        "|---|---|",
        f"| Modèle de base | `{data['model']}` (4 bits) |",
        f"| Exemples (code validé, jeux d'entraînement) | {train['examples']} |",
        f"| Époques | {train['epochs']} |",
        f"| Longueur des exemples (tokens) | {train['tokens_mean']} en moyenne, "
        f"{train['tokens_max']} au plus |",
        f"| Durée | {train['seconds'] / 60:.1f} min (RTX 4070 SUPER) |",
        f"| Mémoire GPU au pic | {train['peak_vram_gb']} Go |",
        f"| Perte (début → fin) | {train['loss_first']:.3f} → {train['loss_last']:.3f} |",
        "",
        "## Évaluation sur des jeux jamais vus à l'entraînement",
        "",
        f"{n} questions du golden dataset sur `personality` et `tgv_regularite`. Même plan, même "
        "prompt, un seul essai par modèle (sans boucle de correction). Le code est exécuté dans "
        "le sandbox ; on compte les faits attendus présents dans ses résultats.",
        "",
        "| Modèle | Code exécuté sans erreur | Tous les faits trouvés | Part moyenne des faits |",
        "|---|---|---|---|",
    ]
    for key, label in (("base", "3B de base"), ("adapte", "3B + adaptateur QLoRA")):
        ran, complete, mean = summary(key)
        lines.append(f"| {label} | {ran}/{n} | {complete}/{n} | {mean:.0%} |")
    lines += ["", "| Question | Base | Adapté |", "|---|---|---|"]
    for r in rows:
        cell = lambda s: f"{s['recall']:.0%}" + ("" if s["ran"] else " (erreur)")  # noqa: E731
        lines.append(f"| `{r['id']}` | {cell(r['base'])} | {cell(r['adapte'])} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
