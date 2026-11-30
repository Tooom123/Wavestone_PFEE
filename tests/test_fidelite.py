"""Fidelite de la synthese : les tables font foi, un chiffre non etaye est reecrit."""

from __future__ import annotations

from agent_data.graph import RunTrace
from agent_data.rendering import synthesize
from agent_data.rendering.fidelity import contradicted_findings, unsupported_claims
from agent_data.schemas import AnalysisPlan, AnalysisStep, Artifact, Finding, Table
from tests.conftest import FakeLLM

PLAN = AnalysisPlan(
    question="Le taux de résiliation varie-t-il selon le type de contrat ?",
    restated_question="Taux de résiliation par type de contrat",
    steps=[AnalysisStep(id="s1", goal="Taux par contrat", method="agregation")],
)

# Les artefacts du run du 15/11 sur cmp_contrat : table juste, constat faux.
TABLE = Artifact(
    id="a1",
    step_id="s1",
    title="Taux de résiliation par type de contrat",
    payload=Table(
        columns=["Contract", "Yes"],
        rows=[["Month-to-month", 0.4270967], ["One year", 0.1126951], ["Two year", 0.0283185]],
    ),
)
WRONG = Artifact(
    id="a2",
    step_id="s3",
    title="Constat",
    payload=Finding(
        statement="Le taux est le plus élevé pour 'Month-to-month' (26.54%) et le plus faible "
        "pour 'Two year' (8.05%).",
        evidence="Month-to-month (26.54%), One year (13.97%), Two year (8.05%)",
        confidence=0.9,
    ),
)
RIGHT = Artifact(
    id="a3",
    step_id="s3",
    title="Constat",
    payload=Finding(
        statement="Les contrats Month-to-month résilient le plus (42,7 %), soit 39,9 points de "
        "plus que les contrats Two year (2,8 %).",
        evidence="table a1",
    ),
)
OTHER = Artifact(
    id="a4",
    step_id="s4",
    title="Corrélation",
    payload=Finding(statement="Corrélation de 0,35 entre ancienneté et facture", evidence=""),
)


def test_le_constat_contredit_par_la_table_est_ecarte() -> None:
    assert contradicted_findings([TABLE, WRONG, RIGHT, OTHER]) == [WRONG]


def test_sans_table_aucun_constat_n_est_ecarte() -> None:
    assert contradicted_findings([WRONG, OTHER]) == []


def test_chiffres_et_annees_non_etayes() -> None:
    answer = "Le mensuel résilie à 42,7 %, contre 26,54 % ; tendance confirmée en 2017."
    assert unsupported_claims(answer, [TABLE], "question") == ["26,54", "2017"]
    assert unsupported_claims("Le mensuel résilie à 42,7 %.", [TABLE], "question") == []


def test_la_synthese_ne_voit_pas_le_constat_contredit() -> None:
    llm = FakeLLM(["Le mensuel résilie le plus : 42,7 %, contre 11,3 % et 2,8 %."])
    trace = RunTrace()
    out = synthesize(PLAN, [TABLE, WRONG], client=llm, trace=trace)  # type: ignore[arg-type]
    assert "26.54" not in llm.prompts[0]
    assert "42,7" in out
    assert trace.guardrail_counts() == {"synthesis": {"constat_contredit": 1}}


def test_un_chiffre_invente_entraine_une_reecriture() -> None:
    llm = FakeLLM(["Le mensuel résilie à 26,54 %.", "Le mensuel résilie à 42,7 %."])
    trace = RunTrace()
    out = synthesize(PLAN, [TABLE], client=llm, trace=trace)  # type: ignore[arg-type]
    assert out == "Le mensuel résilie à 42,7 %."
    assert "26,54" in llm.prompts[1]
    assert trace.guardrail_counts() == {"synthesis": {"chiffre_non_etaye": 1}}


def test_un_chiffre_qui_persiste_est_signale() -> None:
    llm = FakeLLM(["Hausse en 2017.", "Hausse en 2017 et 2018."])
    trace = RunTrace()
    out = synthesize(PLAN, [TABLE], client=llm, trace=trace)  # type: ignore[arg-type]
    assert out.endswith("(Chiffres non retrouves dans les resultats, a verifier : 2017, 2018.)")
    assert trace.guardrail_counts()["synthesis"] == {"chiffre_non_etaye": 1, "chiffre_signale": 1}
