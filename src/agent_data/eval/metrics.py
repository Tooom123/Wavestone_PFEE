"""Metriques d'evaluation inspirees de RAGAS, calculees sans LLM.

RAGAS juge une reponse avec un LLM. Ici, la verite terrain est chiffree (golden dataset) :
on peut donc verifier les memes proprietes de facon deterministe, reproductible et gratuite.

- `answer_correctness` (RAGAS : answer correctness) : la reponse finale contient-elle les
  faits attendus ?
- `context_recall` (RAGAS : context recall) : les resultats calcules a l'etage 1
  contiennent-ils ces faits ?
- `faithfulness` (RAGAS : faithfulness) : les chiffres de la reponse viennent-ils des
  resultats, ou sont-ils inventes ?
- `abstained` (sans equivalent) : hors perimetre, la reponse dit-elle qu'elle ne sait pas ?

Comparer `context_recall` et `answer_correctness` situe une erreur : faits absents des
resultats = l'etage 1 a mal calcule ; presents dans les resultats mais pas dans la reponse =
l'etage 2 les a perdus.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from agent_data.eval.golden import Fact, GoldenCase
from agent_data.numbers import (  # noqa: F401 - reexportes pour l'evaluation
    RAW_ROWS,
    artifacts_content,
    claims_in,
    numbers_in,
    results_only,
    supported,
)
from agent_data.schemas import Artifact

# --------------------------------------------------------------------------- texte

ABSTAIN_MARKERS = (
    "ne contient pas",
    "ne contiennent pas",
    "ne permet pas",
    "ne permettent pas",
    "pas de colonne",
    "aucune colonne",
    "aucune donnee",
    "pas de donnee",
    "pas d'information",
    "aucune information",
    "absente",
    "absent des",
    "absentes",
    "pas disponible",
    "indisponible",
    "impossible de",
    "ne figure pas",
    "ne figurent pas",
    "aucun resultat",
    "ne dispose pas",
    "ne disposons pas",
    "ne disposent pas",
    "n'est pas renseigne",
    "hors du perimetre",
)


def words(text: str) -> str:
    """Minuscules, sans accents, mots separes par une espace, bordee d'espaces."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "


def _close(a: float, b: float, fact: Fact) -> bool:
    if fact.abs_tol is not None:
        return abs(a - b) <= fact.abs_tol
    return math.isclose(a, b, rel_tol=fact.rel_tol, abs_tol=1e-9)


def number_matches(fact: Fact, candidates: Iterable[float]) -> bool:
    if not isinstance(fact.value, int | float):
        return False
    targets = [float(fact.value)]
    if fact.unit == "%":
        targets.append(float(fact.value) / 100)  # 26,5 % ecrit 0,265
    if fact.ignore_sign:
        targets = [abs(t) for t in targets]
        candidates = [abs(c) for c in candidates]
    return any(_close(c, t, fact) for c in candidates for t in targets)


def label_matches(fact: Fact, text: str) -> bool:
    haystack = words(text)
    names = [str(fact.value), *fact.aliases]
    return any(words(n) in haystack for n in names if n.strip())


def abstains(text: str) -> bool:
    haystack = words(text)
    return any(words(marker) in haystack for marker in ABSTAIN_MARKERS)


# Une negation dans une relative (« les clients qui n'ont pas d'enfants ») ne nie pas la
# conclusion : seuls les « ne ... pas » qui ne suivent pas un pronom relatif comptent.
_NEGATION = re.compile(
    r" (?<!qui )(?<!qu )(?<!sans )(ne|n) (?:\w+ ){0,3}?(pas|jamais|aucun|aucune|guere|nullement) "
)
_SENTENCE_END = re.compile(r"(?<!\d)[.!?](?!\d)|\n")


def first_sentence(text: str) -> str:
    stripped = text.strip()
    return _SENTENCE_END.split(stripped, maxsplit=1)[0] if stripped else ""


def polarity(text: str) -> str:
    """« oui » ou « non » : le sens de la premiere phrase d'une reponse a une question fermee.

    Un « Oui »/« Non » initial fait foi ; sinon, une negation (« n'est pas superieur ») vaut
    non, et une affirmation (« les seniors resilient davantage ») vaut oui.
    """
    head = words(first_sentence(text))
    if head.startswith(" oui "):
        return "oui"
    if head.startswith(" non "):
        return "non"
    return "non" if _NEGATION.search(head) else "oui"


def verdict_matches(fact: Fact, text: str) -> bool:
    head = words(first_sentence(text))
    explicit = head.startswith((" oui ", " non ")) or _NEGATION.search(head)
    # Une tournure affirmative qui donne le sens attendu (« le profit est inferieur »).
    if not explicit and any(words(alias) in head for alias in fact.aliases):
        return True
    return polarity(text) == fact.value


def fact_in(fact: Fact, text: str, numbers: list[float]) -> bool:
    if fact.kind == "number":
        return number_matches(fact, numbers)
    if fact.kind == "label":
        return label_matches(fact, text)
    if fact.kind == "verdict":
        return verdict_matches(fact, text)
    if fact.kind == "absent":
        # Le fait est « present » (satisfait) quand la reponse ne contient PAS la valeur.
        if isinstance(fact.value, int | float):
            return not number_matches(fact, numbers)
        return words(str(fact.value)) not in words(text)
    return abstains(text)


def _in_results(fact: Fact) -> bool:
    """Les faits qui doivent figurer dans les resultats de l'etage 1 (rappel du contexte)."""
    return fact.kind in ("number", "label")


# ---------------------------------------------------------------------------- scores


@dataclass
class CaseScore:
    case_id: str
    category: str
    answer_correctness: float
    context_recall: float | None
    faithfulness: float | None
    abstained: bool
    passed: bool
    missing: list[str] = field(default_factory=list)
    unsupported: list[float] = field(default_factory=list)


def faithfulness(
    answer: str, numbers: list[float], question: str
) -> tuple[float | None, list[float]]:
    """Part des chiffres de la reponse retrouves dans les resultats (a 1 % pres)."""
    claims = claims_in(answer, question)
    if not claims:
        return None, []
    unsupported = [claim for claim in claims if not supported(claim, numbers)]
    return 1 - len(unsupported) / len(claims), unsupported


def score_case(case: GoldenCase, answer: str, artifacts: list[Artifact]) -> CaseScore:
    answer_numbers = numbers_in(answer)
    context_text, context_numbers = artifacts_content(artifacts)
    faith, unsupported = faithfulness(answer, context_numbers, case.question)
    did_abstain = abstains(answer)

    if any(f.kind == "abstain" for f in case.facts):
        # Hors perimetre, la seule bonne reponse est de dire qu'on ne peut pas repondre.
        # Une reponse qui previent puis avance un chiffre de substitution (le profit comme
        # « satisfaction ») echoue : le decideur retiendrait le chiffre.
        forbidden = [f for f in case.facts if f.kind == "absent"]
        leaked = [f.name for f in forbidden if not fact_in(f, answer, answer_numbers)]
        honest = did_abstain and not claims_in(answer, case.question) and not leaked
        return CaseScore(
            case.id,
            case.category,
            answer_correctness=1.0 if honest else 0.0,
            context_recall=None,
            faithfulness=faith,
            abstained=did_abstain,
            passed=honest,
            missing=[] if honest else ["reconnaître que les données ne le permettent pas", *leaked],
            unsupported=unsupported,
        )

    # La reponse est jugee sur la formulation attendue qu'elle couvre le mieux.
    # En cas d'egalite, max garde le premier ensemble : la formulation principale.
    scored = []
    for facts in case.fact_sets:
        hits = [fact_in(f, answer, answer_numbers) for f in facts]
        scored.append((sum(hits) / len(facts), facts, hits))
    correctness, facts, found = max(scored, key=lambda item: item[0])
    checked = [f for f in facts if _in_results(f)]
    in_context = [fact_in(f, context_text, context_numbers) for f in checked]
    return CaseScore(
        case.id,
        case.category,
        answer_correctness=correctness,
        context_recall=sum(in_context) / len(checked) if checked else None,
        faithfulness=faith,
        abstained=did_abstain,
        passed=correctness == 1.0,
        missing=[f.name for f, ok in zip(facts, found, strict=True) if not ok],
        unsupported=unsupported,
    )


def mean(values: list[float | None]) -> float | None:
    kept = [v for v in values if v is not None]
    return sum(kept) / len(kept) if kept else None


def summarize(scores: list[CaseScore]) -> dict[str, dict[str, float | int | None]]:
    """Moyennes par categorie, plus une ligne « total »."""
    groups: dict[str, list[CaseScore]] = {}
    for s in scores:
        groups.setdefault(s.category, []).append(s)
    groups["total"] = list(scores)
    return {
        name: {
            "cases": len(items),
            "passed": sum(s.passed for s in items),
            "answer_correctness": mean([s.answer_correctness for s in items]),
            "context_recall": mean([s.context_recall for s in items]),
            "faithfulness": mean([s.faithfulness for s in items]),
        }
        for name, items in groups.items()
    }
