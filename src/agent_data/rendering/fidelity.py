"""Controle de fidelite de la synthese : les chiffres cites doivent venir des resultats.

Deux defauts vus dans le golden dataset et sur le run d'1 Go :

- le code genere peut rediger un « constat » dont les chiffres contredisent sa propre table
  (`cmp_contrat` : la table donne 42,7 % pour les contrats mensuels, le constat 26,54 %, le
  taux global). La synthese reprenait le constat. Les tables calculees font foi : un constat
  qui cite, pour des groupes presents dans une table, des chiffres absents de cette table, est
  ecarte avant la synthese ;
- la synthese peut avancer un chiffre ou une annee absents des resultats (« 2017 et 2018 »
  sur des donnees 2009-2012). Sa reponse est relue avec les regles de la metrique de
  fidelite du golden dataset ; un chiffre non etaye entraine une reecriture.
"""

from __future__ import annotations

import re
from itertools import combinations

from agent_data.numbers import _walk_numbers, artifacts_content, claims_in, results_only, supported
from agent_data.schemas import Artifact

#: Une modalite plus courte (« Yes », « No ») apparait partout dans un texte : on l'ignore.
_MIN_LABEL = 4

#: Au-dela, les combinaisons de chiffres d'une table ne sont plus calculees (cout quadratique).
_MAX_DERIVED = 60

_YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")


def _table_numbers(tables: list[Artifact]) -> list[float]:
    """Les chiffres des tables, et les ecarts et rapports entre eux (« 31 points d'ecart »)."""
    numbers = [n for t in tables for n in _walk_numbers(t.payload.rows)]  # type: ignore[union-attr]
    if len(numbers) <= _MAX_DERIVED:
        for a, b in combinations(numbers, 2):
            numbers += [abs(a - b)] + ([a / b] if b else []) + ([b / a] if a else [])
    return numbers


def _labels(tables: list[Artifact]) -> set[str]:
    return {
        v.lower()
        for t in tables
        for row in t.payload.rows  # type: ignore[union-attr]
        for v in row
        if isinstance(v, str) and len(v) >= _MIN_LABEL
    }


#: Colonnes dont les valeurs entieres sont des annees (« Year », « annee », « Order Date »).
_YEAR_COLUMN = re.compile(r"ann[ée]e|year|date|\ban\b|exercice|period", re.IGNORECASE)


def _table_years(tables: list[Artifact]) -> set[str]:
    """Les annees des tables : dates ecrites en texte, ou entiers d'une colonne d'annees.

    Un entier entre 1900 et 2100 n'est pas une annee par lui-meme : 2 070 circulations
    prevues dans une table de gares en faisaient une, et un constat juste sur 2023 etait
    ecarte (cls_tgv_gare, 01/12).
    """
    years: set[str] = set()
    for t in tables:
        payload = t.payload
        yearish = {i for i, c in enumerate(payload.columns) if _YEAR_COLUMN.search(str(c))}  # type: ignore[union-attr]
        for row in payload.rows:  # type: ignore[union-attr]
            for i, v in enumerate(row):
                if isinstance(v, str):
                    years.update(_YEAR.findall(v))
                elif (
                    i in yearish
                    and isinstance(v, int | float)
                    and float(v).is_integer()
                    and 1900 <= v <= 2100
                ):
                    years.add(str(int(v)))
    return years


def contradicted_findings(artifacts: list[Artifact]) -> list[Artifact]:
    """Constats qui parlent des groupes d'une table avec des chiffres absents de cette table,
    ou qui ne citent que des annees absentes des tables.

    Le second cas est un constat redige d'avance par le code, sans lien avec le calcul : sur le
    run de 10 Go (donnees 2009-2012), « les ventes de 2018 (4 000 000 $) depassent celles de
    2017 », recopie ensuite par la synthese. Le run d'1 Go avait deja cite « 2017 et 2018 ».
    """
    tables = [a for a in results_only(artifacts) if a.payload.kind == "table"]
    if not tables:
        return []
    numbers, labels, years = _table_numbers(tables), _labels(tables), _table_years(tables)
    out = []
    for art in artifacts:
        if art.payload.kind != "finding":
            continue
        text = f"{art.payload.statement} {art.payload.evidence}"
        cited = set(_YEAR.findall(text))
        if years and cited and not cited & years:
            out.append(art)
            continue
        lowered = text.lower()
        if not any(re.search(rf"(?<!\w){re.escape(label)}(?!\w)", lowered) for label in labels):
            continue
        if any(not supported(c, numbers) for c in claims_in(text, "")):
            out.append(art)
    return out


def unsupported_claims(answer: str, artifacts: list[Artifact], context: str) -> list[str]:
    """Chiffres et annees de la reponse absents des resultats (et du contexte : question,
    hypotheses), avec les regles de la metrique de fidelite du golden dataset."""
    text, numbers = artifacts_content(artifacts)
    bad = [_fmt(c) for c in claims_in(answer, context) if not supported(c, numbers)]
    allowed = set(_YEAR.findall(f"{text} {context}")) | {
        str(int(n)) for n in numbers if float(n).is_integer() and 1900 <= n <= 2100
    }
    bad += [y for y in dict.fromkeys(_YEAR.findall(answer)) if y not in allowed]
    return bad


def _fmt(value: float) -> str:
    return f"{value:g}".replace(".", ",")
