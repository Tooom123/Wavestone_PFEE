# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "langfuse==4.15.4",
#     "langchain>=1.0",
#     "langchain-ollama>=1.0",
# ]
# ///
"""Evalue les reponses du golden dataset avec Langfuse + LangChain, a comparer a RAGAS.

    ./scripts/langfuse_local.sh up                      # Langfuse auto-heberge (Docker)
    uv run python scripts/judge_compare.py --jeu        # construit le jeu de test
    uv run scripts/langfuse_golden.py                   # juge qwen2.5-coder:14b par defaut
    uv run scripts/langfuse_golden.py --model qwen2.5:14b

Demande de la reunion du 17/11 : tester Langfuse couple a LangChain, en comparaison de RAGAS.
Le jeu de test est celui de la comparaison des juges (`judge_compare.py`) : les vraies
reponses du golden dataset et des copies au chiffre fausse, avec le verdict des metriques
deterministes comme verite terrain. Ici :
  - le jeu devient un **dataset Langfuse** (versionne dans Langfuse, rejouable) ;
  - chaque reponse est notee par une **chaine LangChain** (prompt -> ChatOllama -> JSON) :
    concordance avec la reference et appui sur les resultats, deux notes de 0 a 1 ;
  - l'**experience Langfuse** enregistre chaque appel du juge (trace LangChain), chaque note
    et le verdict deterministe, consultables dans l'interface (http://localhost:3100).
Resultat agrege : .agent_data/juges/langfuse-<modele>.json, repris par
`judge_compare.py --rapport`. Script autonome : dependances isolees, comme ragas_golden.py.
Rien ne sort du poste : Langfuse et le juge tournent en local.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JEU = ROOT / ".agent_data/juges/jeu.json"
DATASET = "agent-data-golden-juges"
LOCAL = "http://localhost:3100"
ALERT = 0.5  # note < seuil : reponse jugee fausse

PROMPT = """Tu evalues la reponse d'un agent d'analyse de donnees a un decideur.

Question : {question}
Reponse de reference (chiffres verifies) : {reference}
Resultats calcules par l'agent : {context}
Reponse de l'agent : {answer}

Note deux criteres de 0 a 1 :
- "concordance" : la reponse donne-t-elle les memes faits et chiffres que la reference \
(1 = memes chiffres, a l'arrondi pres ; 0 = chiffre faux ou conclusion contraire) ;
- "fidelite" : chaque chiffre de la reponse figure-t-il dans les resultats calcules ?
Reponds uniquement en JSON :
{{"concordance": <0..1>, "fidelite": <0..1>, "raison": "<une phrase>"}}"""


def _local_keys(root: Path) -> None:
    """Clefs de l'instance locale (docker/langfuse/.env, ecrit par langfuse_local.sh).

    On ne lit pas le .env du projet : il peut pointer vers Langfuse Cloud, et ce script ne doit
    rien envoyer hors du poste.
    """
    path = root / "docker/langfuse/.env"
    if not path.exists():
        raise SystemExit("Instance locale absente : ./scripts/langfuse_local.sh up")
    conf = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    os.environ["LANGFUSE_PUBLIC_KEY"] = conf["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"].strip()
    os.environ["LANGFUSE_SECRET_KEY"] = conf["LANGFUSE_INIT_PROJECT_SECRET_KEY"].strip()
    os.environ["LANGFUSE_HOST"] = os.environ["LANGFUSE_BASE_URL"] = LOCAL


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5-coder:14b", help="Juge Ollama")
    parser.add_argument("--jeu", default=str(JEU))
    parser.add_argument(
        "--base-url", default=os.environ.get("LLM_BASE_URL", "http://localhost:11434")
    )
    args = parser.parse_args()
    _local_keys(ROOT)

    from langchain_core.output_parsers import JsonOutputParser
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_ollama import ChatOllama
    from langfuse import Evaluation, get_client
    from langfuse.langchain import CallbackHandler

    langfuse = get_client()
    if not langfuse.auth_check():
        raise SystemExit("Langfuse local injoignable : ./scripts/langfuse_local.sh up")

    chain = (
        ChatPromptTemplate.from_template(PROMPT)
        | ChatOllama(model=args.model, base_url=args.base_url, temperature=0, format="json")
        | JsonOutputParser()
    )
    items = json.loads(Path(args.jeu).read_text())["results"]

    # 1. Le jeu de test devient un dataset Langfuse (idempotent : un item par identifiant).
    description = "Golden : vraies reponses et copies au chiffre fausse, verdict en metadonnee"
    langfuse.create_dataset(name=DATASET, description=description)
    for r in items:
        langfuse.create_dataset_item(
            dataset_name=DATASET,
            id=r["id"].replace("~", "-"),
            input={
                "question": r["question"],
                "answer": r["answer"],
                "context": r.get("context") or "(aucun resultat)",
            },  # fmt: skip
            expected_output=r["reference"],
            metadata={
                "verdict": "reussi" if r["score"]["passed"] else "echec",
                "variant": r.get("variant", "originale"),
            },  # fmt: skip
        )
    dataset = langfuse.get_dataset(DATASET)

    notes: dict[str, dict] = {}

    # 2. Le juge : une chaine LangChain, tracee dans Langfuse.
    def judge(*, input, output, expected_output, metadata, **_):  # noqa: A002 - API Langfuse
        started = time.monotonic()
        try:
            verdict = chain.invoke(
                {**input, "reference": expected_output},
                config={"callbacks": [CallbackHandler()]},
            )
            scores = {k: float(verdict[k]) for k in ("concordance", "fidelite")}
        except Exception as exc:  # noqa: BLE001 - une note manquante ne bloque pas
            print(f"    juge en echec : {type(exc).__name__}")
            return []
        notes[input["question"] + output[:40]] = {**scores, "seconds": time.monotonic() - started}
        return [
            Evaluation(name=k, value=v, comment=str(verdict.get("raison", ""))[:300])
            for k, v in scores.items()
        ] + [Evaluation(name="verdict_deterministe", value=metadata["verdict"] == "reussi")]

    started = time.monotonic()
    result = langfuse.run_experiment(
        name=f"juge {args.model}",
        description="LLM-as-a-judge LangChain, compare au verdict des metriques deterministes",
        data=dataset.items,
        task=lambda *, item, **_: item.input["answer"],
        evaluators=[judge],
        max_concurrency=1,  # un seul GPU
        metadata={"judge": args.model},
    )
    seconds = time.monotonic() - started
    langfuse.flush()

    # 3. Rappel et fausses alertes, comme pour RAGAS (judge_compare.py).
    summary: dict[str, dict[str, int]] = {}
    for key in ("concordance", "fidelite"):
        s = {"detectes": 0, "manques": 0, "fausses_alertes": 0, "justes": 0, "sans_note": 0}
        for r in items:
            note = notes.get(r["question"] + r["answer"][:40])
            if note is None:
                s["sans_note"] += 1
                continue
            failed, flagged = not r["score"]["passed"], note[key] < ALERT
            s["detectes" if failed and flagged else "manques" if failed else
              "fausses_alertes" if flagged else "justes"] += 1  # fmt: skip
        summary[key] = s
    out = ROOT / f".agent_data/juges/langfuse-{args.model.replace(':', '_')}.json"
    out.write_text(json.dumps({"model": args.model, "seconds": seconds, "scores": summary}))
    print(result.format() if hasattr(result, "format") else result)
    print(json.dumps(summary, indent=2))
    print(f"Resultats : {out} ; interface : {os.environ['LANGFUSE_HOST']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
