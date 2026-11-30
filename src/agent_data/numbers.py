"""Les nombres d'un texte ou de resultats d'analyse.

Partage par l'evaluation (`eval/metrics.py`) et par le controle de fidelite de la synthese
(`rendering/fidelity.py`) : une reponse est jugee avec les memes regles en production et
dans le golden dataset.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from typing import Any

from agent_data.schemas import Artifact

_NUMBER = re.compile(
    r"(?<![\w.,])([-−–]?)(\d{1,3}(?:[   ]\d{3})+|\d+)([.,]\d+)?"
    r"(?:\s*(milliards?|mds?|millions?|m€|m\b|k€|k\b|milliers?))?",
    re.IGNORECASE,
)
_SCALE = {
    "milliard": 1e9,
    "milliards": 1e9,
    "md": 1e9,
    "mds": 1e9,
    "million": 1e6,
    "millions": 1e6,
    "m€": 1e6,
    "m": 1e6,
    "k€": 1e3,
    "k": 1e3,
    "millier": 1e3,
    "milliers": 1e3,
}


def numbers_in(text: str) -> list[float]:
    """Nombres d'un texte, en notation francaise ou anglaise.

    « 1,394 » est ambigu (mille trois cent quatre-vingt-quatorze en anglais, un virgule
    quatre en francais) : les deux lectures sont renvoyees, le controle accepte l'une ou
    l'autre. Les multiplicateurs (« 14,9 millions », « 3,6 M€ ») sont appliques.
    """
    out: list[float] = []
    for match in _NUMBER.finditer(text):
        sign, integer, decimals, scale = match.groups()
        integer = re.sub(r"[   ]", "", integer)
        factor = _SCALE.get((scale or "").lower(), 1.0)
        negative = -1.0 if sign else 1.0
        if decimals:
            readings = {float(f"{integer}.{decimals[1:]}")}
            if decimals[0] == "," and len(decimals) == 4 and not scale:
                readings.add(float(integer + decimals[1:]))  # 1,394 lu a l'anglaise
        else:
            readings = {float(integer)}
        out += [negative * factor * r for r in readings]
    return out


def _walk_numbers(value: Any) -> Iterable[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        if math.isfinite(value):
            yield float(value)
    elif isinstance(value, str):
        yield from numbers_in(value)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _walk_numbers(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _walk_numbers(v)


RAW_ROWS = 100
"""Au-dela, une table ou une serie de figure est un extrait de donnees, pas un resultat."""


def _raw_trace(trace: Any) -> bool:
    return isinstance(trace, dict) and any(
        isinstance(v, list) and len(v) > RAW_ROWS for v in trace.values()
    )


def results_only(artifacts: list[Artifact]) -> list[Artifact]:
    """Retire les extraits de donnees brutes (tables longues, nuages de points).

    Un extrait de 2 240 lignes contient presque n'importe quel nombre : le compter comme
    « resultat » gonflerait le rappel du contexte et la fidelite. C'est aussi ce que
    `run_golden.py` conserve pour pouvoir re-noter une evaluation sans relancer l'agent.
    """
    kept = []
    for art in artifacts:
        payload = art.payload
        if payload.kind == "table" and len(payload.rows) > RAW_ROWS:
            continue
        if payload.kind == "figure":
            data = [t for t in payload.spec.get("data", []) if not _raw_trace(t)]
            art = art.model_copy(
                update={"payload": payload.model_copy(update={"spec": {"data": data}})}
            )
        kept.append(art)
    return kept


def artifacts_content(artifacts: list[Artifact]) -> tuple[str, list[float]]:
    """Le texte et les nombres des resultats de l'etage 1, hors donnees brutes."""
    texts: list[str] = []
    numbers: list[float] = []
    for art in results_only(artifacts):
        texts.append(art.title)
        payload = art.payload
        if payload.kind == "table":
            texts += [str(c) for c in payload.columns]
            texts += [str(v) for row in payload.rows for v in row]
            numbers += list(_walk_numbers(payload.rows))
        elif payload.kind == "finding":
            texts += [payload.statement, payload.evidence]
            numbers += numbers_in(f"{payload.statement} {payload.evidence}")
        else:
            numbers += list(_walk_numbers(payload.spec.get("data", [])))
    return "\n".join(texts), numbers


def _claimable(value: float, question: str) -> bool:
    """Nombres a justifier : on ignore les annees, les petits entiers et ceux de la question."""
    if value.is_integer() and (abs(value) <= 12 or 1900 <= value <= 2100):
        return False
    return value not in numbers_in(question)


_MONTHS = (
    "janvier|fevrier|février|mars|avril|mai|juin|juillet|aout|août|septembre|octobre|"
    "novembre|decembre|décembre"
)
_DATES = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}/\d{{1,2}}/\d{{2,4}}\b"
    rf"|\b(?:1er|\d{{1,2}})\s+(?:{_MONTHS})(?:\s+\d{{4}})?",
    re.IGNORECASE,
)


def claims_in(answer: str, question: str) -> list[float]:
    """Les chiffres que la reponse avance (hors dates, annees, petits entiers, chiffres de la
    question). « le 30 decembre 2012 » situe une periode, il n'avance pas de resultat."""
    return [n for n in numbers_in(_DATES.sub(" ", answer)) if _claimable(n, question)]


def supported(claim: float, numbers: Iterable[float]) -> bool:
    """Vrai si un chiffre avance figure parmi `numbers`, a 1 % pres (taux en % ou en fraction)."""
    variants = (claim, claim / 100, claim * 100)
    return any(math.isclose(v, n, rel_tol=0.01, abs_tol=0.005) for v in variants for n in numbers)
