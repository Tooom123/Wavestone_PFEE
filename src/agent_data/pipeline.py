"""Enchainement des deux etages.

Les deux etages restent utilisables separement — c'est le decoupage demande par Wavestone.
Cette fonction ne fait que les relier, via le contrat d'artefacts.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from agent_data.cache import CacheHit, llm_judge
from agent_data.graph import PlanApproval, RunTrace, Stage1
from agent_data.rendering import Report, synthesize
from agent_data.schemas import AgentState, AnalysisPlan, Artifact


def analyze(
    question: str,
    csv_paths: Sequence[Path | str],
    *,
    stage1: Stage1 | None = None,
    approve_plan: PlanApproval | None = None,
    trace: RunTrace | None = None,
    use_cache: bool = True,
) -> tuple[Report, AgentState]:
    """Execute l'analyse de bout en bout et retourne le rapport et l'etat final.

    Avec un cache (`CACHE_PATH`), une question deja traitee sur les memes fichiers est servie
    sans recalcul, et une analyse reussie y est enregistree (voir `cache.py`).
    """
    stage1 = stage1 or Stage1()
    cache, scope = stage1.cache, ""
    if cache is not None and use_cache:
        scope = cache.scope(csv_paths)
        hit = cache.lookup(question, scope, judge=llm_judge(stage1.clients["planner"]))
        if hit is not None:
            return _from_cache(question, hit, trace)

    state = stage1.run(question, csv_paths, approve_plan=approve_plan, trace=trace)

    if state.plan is None:
        raise RuntimeError("Aucun plan n'a pu etre produit pour cette question.")

    if trace is not None:
        trace.emit("stage", name="synthesis", model=stage1.settings.model_for("synthesis"))
    synthesis = synthesize(
        state.plan,
        state.artifacts,
        client=stage1.clients["synthesis"],
        trace=trace,
        verifier=stage1.clients["critic"],
    )
    if cache is not None and _cacheable(state, trace):
        cache.store(
            question,
            scope or cache.scope(csv_paths),
            plan=state.plan.model_dump(mode="json"),
            artifacts=[a.model_dump(mode="json") for a in state.artifacts],
            synthesis=synthesis,
            code=state.code or "",
        )
    return Report.build(state.plan, state.artifacts, synthesis), state


#: Garde-fous qui laissent dans la reponse une mention « a verifier » : pas de mise en cache.
_FLAGS = {"chiffre_signale", "conclusion_signalee"}


def _cacheable(state: AgentState, trace: RunTrace | None) -> bool:
    """Seule une analyse reussie et fidele est reutilisable : resultat accepte par la critique,
    aucun chiffre ni sens de conclusion signale a verifier dans la synthese."""
    accepted = state.critique is not None and state.critique.is_satisfactory
    flagged = trace is not None and any(g["name"] in _FLAGS for g in trace.guardrails)
    return (
        bool(state.plan and state.plan.answerable and state.artifacts and accepted) and not flagged
    )


def _from_cache(question: str, hit: CacheHit, trace: RunTrace | None) -> tuple[Report, AgentState]:
    entry = hit.entry
    plan = AnalysisPlan.model_validate(entry.plan)
    artifacts = [Artifact.model_validate(a) for a in entry.artifacts]
    state = AgentState(question=question, plan=plan, artifacts=artifacts, code=entry.code)
    if trace is not None:
        trace.add(f"cache : reponse {hit.kind} (« {entry.question} »)")
        trace.emit(
            "cache",
            match=hit.kind,
            question=entry.question,
            similarity=hit.similarity,
            created_at=entry.created_at,
        )
    return Report.build(plan, artifacts, entry.synthesis), state
