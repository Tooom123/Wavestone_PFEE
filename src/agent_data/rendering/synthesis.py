"""Etage 2 : artefacts JSON -> synthese en langage naturel.

Cet etage ne voit que les artefacts produits par l'etage 1, jamais les donnees ni le code.
C'est ce qui le rend evaluable separement : a artefacts identiques, la synthese doit etre
reproductible.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from agent_data.llm import LLMClient, get_client
from agent_data.numbers import artifacts_content, numbers_in
from agent_data.polarity import first_sentence, is_closed_question, polarity, words
from agent_data.rendering.fidelity import contradicted_findings, unsupported_claims
from agent_data.schemas import AnalysisPlan, Artifact

if TYPE_CHECKING:
    from agent_data.graph import RunTrace

SYSTEM_PROMPT = """Tu restitues des resultats d'analyse a un decideur non technique.

Regles :
- Tu reponds a la question posee, directement, des la premiere phrase.
- Tu t'appuies uniquement sur les resultats fournis : aucun chiffre invente.
- Tu recopies les chiffres sans les arrondir au-dela d'une decimale : 41,68 % s'ecrit 41,7 % \
ou 41,68 %, jamais « 42 % » ni « environ 40 % » ; 1 106,03 s'ecrit 1 106, jamais « 1 100 ».
- Tu rappelles les hypotheses retenues quand elles changent la lecture du resultat.
- Quand tu compares des groupes, tu cites la valeur de chaque groupe (taux, moyenne) avant \
de conclure, et ta conclusion va dans le sens de ces valeurs : si les seniors partent a \
41 % contre 24 %, ils partent davantage, quel que soit le coefficient d'un modele.
- Pas de jargon statistique inutile, pas de code, pas de Markdown."""

_TEMPLATE = """Question posee :
{question}

Reformulation analysee :
{restated}

Hypotheses retenues :
{assumptions}

Resultats obtenus :
{artifacts}

Redige la reponse au decideur en 3 a 6 phrases."""

_RETRY = """

Ta reponse precedente :
{answer}

Elle cite des chiffres ou des annees absents des resultats : {claims}. Reecris-la en ne citant \
que des chiffres et des annees qui figurent dans les resultats ci-dessus, recopies tels quels \
(arrondis au plus a l'unite ou a la decimale, jamais a la dizaine, a la centaine ou au millier)."""

_NO_NUMBER = """

Ta reponse precedente :
{answer}

Elle ne cite aucun chiffre des resultats ci-dessus. Reecris-la : reponds a la question posee en \
3 a 6 phrases, en citant les chiffres cles des resultats."""

_LABELS = """

Ta reponse precedente :
{answer}

Elle abrege des noms qui figurent dans les resultats : {labels}. Reecris-la en recopiant ces \
noms en entier, tels qu'ils apparaissent dans les resultats."""

_UNVERIFIED = " (Chiffres non retrouves dans les resultats, a verifier : {claims}.)"


#: Au-dela de cette longueur, une cellule de texte est coupee : les commentaires libres
#: (recits d'incidents du jeu SNCF, plusieurs centaines de caracteres) noyaient la question
#: dans le contexte de la synthese. Ce sont aussi des donnees non fiables : moins il en entre
#: dans le prompt, moins une consigne cachee a de place.
_MAX_CELL_CHARS = 80

#: Au-dela de cette proportion de valeurs distinctes, une colonne texte est suspecte.
_IDENTIFIER_RATIO = 0.9

#: En dessous de ce nombre de modalites, une colonne texte est une categorie metier
#: (« Furniture », « Technology »...) : elle doit rester lisible, la synthese en a besoin.
_MAX_CATEGORY_VALUES = 25


def _is_identifier_column(values: list) -> bool:
    """Vrai si une colonne se comporte comme un identifiant plutot qu'une categorie.

    Le critere decisif est le nombre **absolu** de modalites, pas leur proportion : une
    table de 3 categories a 100 % de valeurs distinctes sans etre un identifiant.
    """
    textual = [v for v in values if isinstance(v, str)]
    if len(textual) < len(values) * 0.9 or not textual:
        return False

    distinct = set(textual)
    if len(distinct) <= _MAX_CATEGORY_VALUES:
        return False  # categorie metier : on la garde lisible

    return len(distinct) >= _IDENTIFIER_RATIO * len(textual)


def summarize_for_llm(payload, *, max_rows: int) -> tuple[list[str], list[list], str]:
    """Reduit une table a ce que l'etage 2 a le droit de voir.

    L'artefact stocke conserve ses valeurs — le rapport en a besoin. Mais une colonne
    d'identifiants n'a rien a faire dans le contexte du LLM : elle est remplacee par un
    marqueur, et les colonnes numeriques par leurs bornes. Le modele peut alors decrire
    la tendance sans citer un client nommement.
    """
    columns = list(payload.columns)
    rows = payload.rows
    masked_indices = {
        index
        for index in range(len(columns))
        if _is_identifier_column([row[index] for row in rows if index < len(row)])
    }

    note = ""
    if masked_indices:
        names = ", ".join(columns[i] for i in sorted(masked_indices))
        note = f"\n  (colonne(s) d'identifiants masquee(s) : {names} — ne pas citer de valeur)"

    kept: list[list] = []
    for row in rows[:max_rows]:
        mask = "<identifiant masque>"
        kept.append([mask if i in masked_indices else _short(v) for i, v in enumerate(row)])
    return columns, kept, note


def _short(value: object) -> object:
    """Coupe une cellule de texte trop longue ; les autres valeurs passent telles quelles."""
    if isinstance(value, str) and len(value) > _MAX_CELL_CHARS:
        return " ".join(value[:_MAX_CELL_CHARS].split()) + "…"
    return value


def describe_artifacts(artifacts: list[Artifact], *, max_rows: int = 12) -> str:
    """Rend les artefacts sous forme lisible pour le prompt de synthese.

    Les identifiants sont masques : voir :func:`summarize_for_llm`.
    """
    if not artifacts:
        return "(aucun resultat)"

    blocks: list[str] = []
    for art in artifacts:
        payload = art.payload
        if payload.kind == "table":
            columns, shown, note = summarize_for_llm(payload, max_rows=max_rows)
            head = " | ".join(columns)
            rows = [" | ".join(str(v) for v in row) for row in shown]
            extra = (
                f"\n  ... ({len(payload.rows) - max_rows} lignes supplementaires)"
                if len(payload.rows) > max_rows
                else ""
            )
            blocks.append(f"[{art.title}]\n  {head}\n  " + "\n  ".join(rows) + extra + note)
        elif payload.kind == "finding":
            confidence = f" (confiance {payload.confidence:.0%})" if payload.confidence else ""
            blocks.append(f"[{art.title}] {payload.statement}{confidence} — {payload.evidence}")
        else:  # figure
            blocks.append(f"[{art.title}] figure disponible")
    return "\n\n".join(blocks)


def _numbers_of(artifacts: list[Artifact]) -> list[float]:
    return artifacts_content(artifacts)[1]


def synthesize(
    plan: AnalysisPlan,
    artifacts: list[Artifact],
    *,
    client: LLMClient | None = None,
    trace: RunTrace | None = None,
    verifier: LLMClient | None = None,
) -> str:
    """Produit la reponse en langage naturel destinee au decideur.

    Avec un `verifier` (un second modele, le critique), une question fermee (oui/non) fait
    controler le sens de la conclusion : « Non, les seniors ne resilient pas davantage »
    devant 41 % contre 24 % est reecrit une fois, puis signale si le defaut persiste.

    Deux garde-fous de fidelite (voir `rendering/fidelity.py`) : les constats contredits par
    une table sont ecartes avant la redaction ; une reponse qui cite un chiffre absent des
    resultats est reecrite une fois, puis signalee si le defaut persiste.
    """
    if not plan.answerable:
        return abstention(plan)
    if not artifacts:
        return (
            "L'analyse n'a produit aucun resultat exploitable. "
            "La question doit etre reformulee ou les donnees completees."
        )

    contradicted = contradicted_findings(artifacts)
    if contradicted:
        artifacts = [a for a in artifacts if a not in contradicted]
        if trace is not None:
            trace.block("synthesis", "constat_contredit", "; ".join(a.title for a in contradicted))

    client = client or get_client()
    assumptions = "\n".join(f"  - {a}" for a in plan.assumptions) or "  (aucune)"
    prompt = _TEMPLATE.format(
        question=plan.question,
        restated=plan.restated_question,
        assumptions=assumptions,
        artifacts=describe_artifacts(artifacts),
    )
    context = f"{plan.question} {plan.restated_question} {assumptions}"
    answer = client.complete(prompt, system=SYSTEM_PROMPT)
    if verifier is not None and is_closed_question(plan.question):
        answer = _check_conclusion(
            answer, prompt, plan.question, describe_artifacts(artifacts), client, verifier, trace
        )
    if not numbers_in(answer) and _numbers_of(artifacts):
        # Une reponse sans aucun chiffre, alors que les resultats en ont : la synthese a derive
        # (observe : une lettre « Monsieur/Madame le Decideur » sans un seul taux).
        if trace is not None:
            trace.block("synthesis", "reponse_sans_chiffre", first_sentence(answer)[:200])
        answer = client.complete(prompt + _NO_NUMBER.format(answer=answer), system=SYSTEM_PROMPT)
    shortened = shortened_labels(answer, artifacts)
    if shortened:
        # « ITALIE et PARIS LYON » devenu « Italie et Paris » : la gare n'est plus la bonne.
        if trace is not None:
            trace.block("synthesis", "libelle_abrege", ", ".join(shortened))
        retry = prompt + _LABELS.format(answer=answer, labels=", ".join(shortened))
        answer = client.complete(retry, system=SYSTEM_PROMPT)
    claims = unsupported_claims(answer, artifacts, context)
    if not claims:
        return answer

    if trace is not None:
        trace.block("synthesis", "chiffre_non_etaye", ", ".join(claims))
    retry = prompt + _RETRY.format(answer=answer, claims=", ".join(claims))
    answer = client.complete(retry, system=SYSTEM_PROMPT)
    claims = unsupported_claims(answer, artifacts, context)
    if claims:
        if trace is not None:
            trace.block("synthesis", "chiffre_signale", ", ".join(claims))
        answer = answer.rstrip() + _UNVERIFIED.format(claims=", ".join(claims))
    return answer


def shortened_labels(answer: str, artifacts: list[Artifact]) -> list[str]:
    """Les noms en plusieurs mots d'un constat que la reponse n'a gardes qu'en partie.

    Un nom est une valeur texte d'une table (« PARIS LYON ») citee par un constat. Il est
    abrege quand la reponse en cite le premier mot mais pas le nom entier.
    """
    cells = {
        value
        for art in artifacts
        if art.payload.kind == "table"
        for row in art.payload.rows
        for value in row
        if isinstance(value, str) and 1 < len(value.split()) <= 5 and len(value) <= 40
    }
    said = words(answer)
    out: list[str] = []
    for art in artifacts:
        if art.payload.kind != "finding":
            continue
        statement = words(art.payload.statement)
        for label in sorted(cells):
            name = words(label)
            if name in statement and name not in said and f" {name.split()[0]} " in said:
                out.append(label)
    return sorted(set(out))


# ------------------------------------------------------------- sens de la conclusion

_EXPECTED = """Question posee a un decideur : {question}

Resultats calcules :
{artifacts}

D'apres ces seuls resultats chiffres, la reponse a la question est-elle oui ou non ? Lis la \
question avec soin : a « les clients avec enfants depensent-ils moins ? », s'ils depensent 406 \
contre 1 106, la reponse est OUI. Reponds par un seul mot : OUI ou NON."""

_RETRY_CONCLUSION = """

Ta reponse precedente :
{answer}

Sa premiere phrase conclut a l'inverse de ce que montrent les resultats chiffres : la reponse \
a la question est « {expected} ». Reecris la reponse en commencant par « {expected}, » suivi de \
la conclusion avec les mots de la question (« Oui, les seniors resilient davantage : 41 % \
contre 24 % »)."""

_UNSURE_CONCLUSION = " (Sens de la conclusion a verifier au regard des chiffres ci-dessus.)"


def _expected_answer(verifier: LLMClient, question: str, artifacts: str) -> str | None:
    """« oui » ou « non » selon le second modele, lu sur les seuls chiffres ; None s'il hesite."""
    reply = verifier.complete(_EXPECTED.format(question=question, artifacts=artifacts))
    first = re.findall(r"[a-z]+", words(reply))[:1]
    return first[0] if first and first[0] in ("oui", "non") else None


def _check_conclusion(
    answer: str,
    prompt: str,
    question: str,
    artifacts: str,
    client: LLMClient,
    verifier: LLMClient,
    trace: RunTrace | None,
) -> str:
    """Compare le sens de la premiere phrase (regles deterministes, `polarity.py`) a la
    reponse que donnent les chiffres selon un second modele."""
    expected = _expected_answer(verifier, question, artifacts)
    if expected is None or polarity(answer) == expected:
        return answer
    if trace is not None:
        trace.block("synthesis", "conclusion_contredite", first_sentence(answer)[:200])
    retry = prompt + _RETRY_CONCLUSION.format(answer=answer, expected=expected.capitalize())
    answer = client.complete(retry, system=SYSTEM_PROMPT)
    if polarity(answer) != expected:
        if trace is not None:
            trace.block("synthesis", "conclusion_signalee", first_sentence(answer)[:200])
        answer = answer.rstrip() + _UNSURE_CONCLUSION
    return answer


def abstention(plan: AnalysisPlan) -> str:
    """Reponse fixe quand les donnees ne couvrent pas la question : ni LLM, ni chiffre.

    Le texte est ecrit ici plutot que par le modele : une reponse hors perimetre doit dire
    clairement qu'elle ne sait pas, sans proposer d'indicateur de substitution.
    """
    reason = plan.unanswerable_reason.strip().rstrip(".") or "l'information demandée n'y figure pas"
    return (
        f"Les données disponibles ne permettent pas de répondre à cette question : {reason}. "
        "Aucun calcul n'a été lancé. Pour y répondre, il faudrait des données qui contiennent "
        "cette information."
    )
