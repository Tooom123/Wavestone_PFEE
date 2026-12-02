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


# ------------------------------------------------------------ sens de la conclusion


def test_questions_fermees_detectees() -> None:
    from agent_data.polarity import is_closed_question

    assert is_closed_question("Les clients seniors résilient-ils davantage que les autres ?")
    assert is_closed_question("Le profit de 2012 est-il supérieur à celui de 2011 ?")
    assert not is_closed_question("Quel est le taux de résiliation global ?")
    assert not is_closed_question("Sur quelle catégorie les clients dépensent-ils le plus ?")
    assert not is_closed_question("Pour combien de clients le statut est-il inconnu ?")
    assert not is_closed_question("Comment le chiffre d'affaires a-t-il évolué ?")


def _seniors_plan():
    from agent_data.schemas import AnalysisPlan, AnalysisStep

    return AnalysisPlan(
        question="Les clients seniors résilient-ils davantage que les autres ?",
        restated_question="Comparer le taux de résiliation des seniors et des autres",
        steps=[AnalysisStep(id="s1", goal="Taux par groupe", method="groupby")],
    )


def _seniors_artifacts():
    from agent_data.schemas import Artifact, Table

    table = Table(columns=["SeniorCitizen", "taux"], rows=[[1, 41.68], [0, 23.65]])
    return [Artifact(id="a1", step_id="s1", title="Taux de résiliation", payload=table)]


def test_conclusion_a_contresens_reecrite() -> None:
    """Le cas du 01/12 : chiffres justes, « Non » a contresens."""
    from agent_data.graph import RunTrace
    from agent_data.rendering import synthesize
    from tests.conftest import FakeLLM

    wrong = "Non, les seniors ne résilient pas davantage : 41,68 % contre 23,65 %."
    right = "Oui, les seniors résilient davantage : 41,68 % contre 23,65 %."
    writer = FakeLLM([wrong, right])
    verifier = FakeLLM(["OUI"])  # d'apres les chiffres, la reponse est oui
    trace = RunTrace()
    answer = synthesize(_seniors_plan(), _seniors_artifacts(), client=writer, trace=trace,
                        verifier=verifier)  # fmt: skip
    assert answer.startswith("Oui, les seniors résilient davantage")
    assert [g["name"] for g in trace.guardrails] == ["conclusion_contredite"]
    assert "41.68" in verifier.prompts[0] and len(verifier.prompts) == 1


def test_conclusion_toujours_fausse_signalee() -> None:
    from agent_data.graph import RunTrace
    from agent_data.rendering import synthesize
    from tests.conftest import FakeLLM

    wrong = "Non, les seniors ne résilient pas davantage : 41,68 % contre 23,65 %."
    trace = RunTrace()
    answer = synthesize(_seniors_plan(), _seniors_artifacts(), client=FakeLLM([wrong, wrong]),
                        trace=trace, verifier=FakeLLM(["OUI"]))  # fmt: skip
    assert answer.endswith("(Sens de la conclusion a verifier au regard des chiffres ci-dessus.)")
    assert [g["name"] for g in trace.guardrails] == ["conclusion_contredite",
                                                     "conclusion_signalee"]  # fmt: skip


def test_sans_verificateur_ou_question_ouverte_aucun_appel() -> None:
    from agent_data.rendering import synthesize
    from tests.conftest import FakeLLM

    verifier = FakeLLM([])
    plan = _seniors_plan().model_copy(update={"question": "Quel est le taux des seniors ?"})
    synthesize(plan, _seniors_artifacts(), client=FakeLLM(["Le taux est de 41,68 %."]),
               verifier=verifier)  # fmt: skip
    assert verifier.prompts == []


def test_reponse_sans_chiffre_reecrite() -> None:
    """tmp_tgv_annulations, 01/12 : une lettre « Monsieur/Madame » sans un seul taux."""
    from agent_data.graph import RunTrace
    from agent_data.rendering import synthesize
    from tests.conftest import FakeLLM

    plan = _seniors_plan().model_copy(update={"question": "Quel est le taux des seniors ?"})
    writer = FakeLLM(["Monsieur, la fiabilite varie selon les periodes.",
                      "Le taux de résiliation des seniors est de 41,68 %."])  # fmt: skip
    trace = RunTrace()
    answer = synthesize(plan, _seniors_artifacts(), client=writer, trace=trace)
    assert "41,68" in answer
    assert [g["name"] for g in trace.guardrails] == ["reponse_sans_chiffre"]


def test_le_constat_aux_annees_absentes_est_ecarte() -> None:
    """Run de 10 Go : donnees 2009-2012, constat sur 2016-2018 aux chiffres inventes."""
    years = Artifact(
        id="t",
        step_id="s1",
        title="CA par annee",
        payload=Table(columns=["Year", "Sales"],
                      rows=[[2009, 22889300359.07], [2012, 20229163481.56]]),
    )  # fmt: skip
    invented = Artifact(
        id="f",
        step_id="s2",
        title="Constat",
        payload=Finding(statement="Les ventes de 2018 depassent celles de 2017",
                        evidence="2018 : 4 000 000 contre 3 000 000 en 2017"),
    )  # fmt: skip
    fair = Artifact(
        id="g",
        step_id="s2",
        title="Constat",
        payload=Finding(statement="Le CA baisse entre 2009 et 2012", evidence="voir table"),
    )
    assert contradicted_findings([years, invented, fair]) == [invented]
    assert contradicted_findings([invented]) == []  # sans table, rien a comparer


def test_un_total_n_est_pas_une_annee() -> None:
    """cls_tgv_gare : 2 070 circulations dans une table de gares, constat juste sur 2023."""
    gares = Artifact(
        id="t",
        step_id="s2",
        title="Circulations par gare",
        payload=Table(columns=["Gare de départ", "Nombre de circulations prévues"],
                      rows=[["PARIS LYON", 12787], ["LILLE", 2070], ["NANTES", 1958]]),
    )  # fmt: skip
    finding = Artifact(
        id="f",
        step_id="s3",
        title="Constat",
        payload=Finding(statement="En 2023, la gare la plus desservie est PARIS LYON avec 12787"),
    )
    assert contradicted_findings([gares, finding]) == []
