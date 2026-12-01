"""Executeur : plan d'analyse -> code Python.

Parti pris « code-as-action » : l'agent ecrit du pandas/scikit-learn reellement execute,
plutot que d'appeler des fonctions predefinies. C'est ce qui garde l'espace d'analyse
ouvert (statistiques comme ML), et c'est ce qui impose le sandbox.

Le code genere doit deposer ses resultats dans `/workspace/out/` au format du contrat
d'artefacts : c'est la frontiere entre l'etage 1 et l'etage 2.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from agent_data.llm import LLMClient, get_client
from agent_data.llm.parsing import extract_python
from agent_data.profiling.profiler import LARGE_FILE_MB
from agent_data.sandbox import MountedDataset
from agent_data.schemas import AnalysisPlan, Critique, DatasetProfile

if TYPE_CHECKING:
    from agent_data.cache import CacheEntry

SYSTEM_PROMPT = """Tu ecris du code Python d'analyse de donnees, execute dans un \
conteneur isole, sans acces reseau.

Contraintes absolues :
- Bibliotheques disponibles : pandas, numpy, scipy, scikit-learn, plotly, duckdb, json.
- Aucun acces reseau, aucun `pip install`, aucune lecture hors des chemins indiques.
- Tu lis les CSV avec `pandas.read_csv`, pas avec DuckDB, sauf pour un fichier signale \
volumineux : suis alors la consigne « Fichiers volumineux ».
- Les noms de colonnes contenant un espace s'ecrivent df['Order Date'] : jamais dans une
  requete SQL, ou ils seraient pris pour des chaines de caracteres.
- Tu convertis explicitement les colonnes de dates avec `pd.to_datetime` avant d'en
  extraire une annee ou un mois.
- Toute valeur ecrite dans un artefact doit etre un type Python natif (int, float, str) :
  convertis les types numpy avec int(), float() ou .item().
- Avant tout calcul numerique global (corr(), mean(), une regression), restreins-toi aux
  colonnes numeriques : `df.select_dtypes(include='number')`. Un `df.corr()` sur un
  tableau contenant du texte echoue.
- Pour un modele de ML, encode les colonnes categorielles (`pd.get_dummies`) et retire
  les identifiants avant l'entrainement.
- Tu ecris tes resultats dans /workspace/out/ sous forme de fichiers JSON d'artefacts.
- Tu reponds UNIQUEMENT par un bloc de code Python, sans explication autour."""

_ARTIFACT_CONTRACT = """Pour enregistrer tes resultats, utilise le module `agent_out`,
deja installe. N'ecris jamais les fichiers JSON toi-meme :

    from agent_out import save_table, save_figure, save_finding   # <- ligne obligatoire
    from agent_out import numeric_only, encode_features

    save_table(df, "Marge moyenne par categorie", step_id="s1")
    save_figure(fig, "Evolution du CA", step_id="s2")
    save_finding("La categorie Furniture est la moins rentable",
                 evidence="marge moyenne 68 EUR contre 429 pour Technology",
                 confidence=0.9, step_id="s3")

`save_table` accepte un DataFrame pandas, `save_figure` une figure Plotly, et
`save_finding` une phrase de conclusion adossee a un chiffre.

Deux helpers evitent les erreurs les plus frequentes :
  - `numeric_only(df)` avant tout calcul global : `numeric_only(df).corr()`, jamais
    `df.corr()` qui echoue des qu'une colonne texte traine.
  - `encode_features(df, target="Churn")` avant un modele : il encode les categorielles,
    retire les identifiants et retourne (X, y) prets a l'emploi.

Commence toujours ton script par cette ligne d'import, sans quoi il echouera sur un
NameError. Termine toujours par au moins un `save_finding` qui repond a la question
posee."""


_LARGE_FILES_RULE = """Fichiers volumineux : {names}.
Le conteneur n'a que 2 Go de memoire et un CSV d'1 Go en occupe environ 3 une fois lu par
pandas : ne charge JAMAIS ces fichiers entiers avec pandas.read_csv.
  - Agrege avec DuckDB, qui parcourt le fichier sans le charger. Dans le SQL, les noms de
    colonnes s'ecrivent entre guillemets doubles ; le resultat est un DataFrame pandas :
        import duckdb
        t = duckdb.sql(\"\"\"
            SELECT "Ma categorie" AS categorie, sum("Mon montant") AS total
            FROM read_csv('{path}', strict_mode=false)
            GROUP BY categorie ORDER BY total DESC
        \"\"\").df()
        save_table(t, "Total par categorie", step_id="s1")
  - Si tu as besoin de pandas (modele, test statistique), charge seulement les colonnes
    utiles d'un echantillon :
        df = duckdb.sql(\"\"\"SELECT "Col A", "Col B" FROM read_csv('{path}', strict_mode=false)
                           USING SAMPLE 200000 ROWS\"\"\").df()"""
# Texte de prompt, jamais execute par l'agent : rempli par `.replace`, pas par une f-string.


def _large_files_rule(large: list[MountedDataset]) -> str:
    """Consigne pour les gros fichiers : agreger sans charger (docs/scalabilite.md).

    Mesure : un CSV d'1 Go occupe ~2,9 Go une fois lu par pandas, au-dela des 2 Go du
    sandbox ; DuckDB l'agrege en ~250 Mo.
    """
    if not large:
        return ""
    names = ", ".join(f"'{d.container_path}'" for d in large)
    path = large[0].container_path
    return _LARGE_FILES_RULE.replace("{names}", names).replace("{path}", path)


def build_prompt(
    plan: AnalysisPlan,
    profiles: list[DatasetProfile],
    datasets: list[MountedDataset],
    *,
    critique: Critique | None = None,
    previous_code: str | None = None,
    previous_error: str | None = None,
    reference: CacheEntry | None = None,
) -> str:
    """Construit le prompt de generation de code.

    Quand une critique est fournie, le prompt devient une demande de correction : c'est
    ce qui referme la boucle agentique.
    """
    sizes = {p.name: p for p in profiles}
    paths = "\n".join(
        f"  - '{d.container_path}' (dataset '{d.name}'"
        + (
            f", {sizes[d.name].row_count} lignes, {sizes[d.name].size_mb:.0f} Mo"
            if d.name in sizes
            else ""
        )
        + ")"
        + (
            f" — separateur '{sep}' : pd.read_csv('{d.container_path}', sep='{sep}')"
            if d.name in sizes and (sep := sizes[d.name].separator) != ","
            else ""
        )
        for d in datasets
    )
    large = [d for d in datasets if d.name in sizes and sizes[d.name].size_mb >= LARGE_FILE_MB]
    steps = "\n".join(
        f"  {s.id}. {s.goal} — methode : {s.method}"
        + (f" — colonnes : {', '.join(s.columns)}" if s.columns else "")
        for s in plan.steps
    )
    schema = "\n".join(
        f"  {p.name} : " + ", ".join(f"{c.name} ({c.kind.value})" for c in p.columns)
        for p in profiles
    )

    sections = [
        f"Question analysee :\n{plan.restated_question}",
        "Hypotheses retenues :\n" + "\n".join(f"  - {a}" for a in plan.assumptions)
        if plan.assumptions
        else "",
        f"Plan a implementer :\n{steps}",
        f"Fichiers CSV disponibles :\n{paths}",
        f"Colonnes :\n{schema}",
        _large_files_rule(large),
        _ARTIFACT_CONTRACT,
    ]

    if previous_code and (critique or previous_error):
        problem = previous_error or ""
        if critique:
            problem = "\n".join(critique.issues) + (
                f"\nCorrection attendue : {critique.suggestion}" if critique.suggestion else ""
            )
        hint = error_hint(previous_error, previous_code)
        if hint:
            problem += f"\nIndice : {hint}"
        sections.append(
            "Le code precedent doit etre corrige.\n"
            f"Code precedent :\n```python\n{previous_code}\n```\n"
            f"Probleme constate :\n{problem}\n"
            "Produis une version corrigee et complete."
        )
    else:
        if reference is not None:
            sections.append(
                "Code deja valide sur ces memes fichiers pour une question proche "
                f"(« {reference.question} ») :\n```python\n{reference.code}\n```\n"
                "Reutilise ce qui s'applique (lecture, nettoyage, calculs communs) et adapte "
                "le reste au plan ci-dessus : la question n'est pas forcement la meme."
            )
        sections.append("Produis le script complet qui implemente ce plan.")

    return "\n\n".join(s for s in sections if s)


#: Erreurs pandas recurrentes, et la correction a suggerer. Le message d'erreur est expurge des
#: valeurs de donnees (`redact_data_values`) : l'indice redit en clair ce qu'il signifie.
_HINTS = (
    (
        ("could not convert string", "to numeric", "dtype->object", "unsupported operand type"),
        "une colonne texte est utilisee dans un calcul numerique (moyenne, somme, correlation). "
        "Verifie son type dans les colonnes ci-dessus et convertis-la avant le calcul : pour une "
        "colonne Yes/No, `(df['Col'] == 'Yes').astype(int)` ; pour des nombres stockes en texte, "
        "`pd.to_numeric(df['Col'], errors='coerce')`.",
    ),
    (
        ("unterminated string literal",),
        "erreur de syntaxe : un nom de colonne contient sans doute une apostrophe "
        "(« Gare d'arrivée ») et coupe la chaine. Ecris-le entre guillemets doubles : "
        'df["Gare d\'arrivée"].',
    ),
    (
        ("can only use .dt accessor",),
        "la colonne de dates est encore du texte (« 2018-01 ») : convertis-la d'abord avec "
        "`pd.to_datetime(df['Date'])` avant `.dt.year`, ou prends l'annee avec `.str[:4]`.",
    ),
    (
        ("is out of bounds for axis 0 with size 0", "can only convert an array of size 1"),
        "la selection est vide : la ligne cherchee n'existe pas, ou plus, dans le tableau (un "
        "`dropna`, un filtre ou un `pct_change` precedent l'a peut-etre retiree). Lis la valeur "
        "avant de modifier le tableau, ou dans le tableau d'origine, et verifie qu'une selection "
        "n'est pas vide avant `.values[0]` ou `.item()`.",
    ),
)


def error_hint(error: str | None, code: str = "") -> str:
    """Un indice de correction deterministe pour une erreur d'execution connue, sinon ''.

    Le code precedent precise l'indice : une selection vide apres un `dropna` sur le tableau
    d'un `pct_change` vient presque toujours de la premiere annee, retiree puis cherchee.
    """
    text = (error or "").lower()
    hint = next((hint for keys, hint in _HINTS if any(k in text for k in keys)), "")
    if hint.startswith("la selection est vide") and "dropna" in code and "pct_change" in code:
        hint += (
            " Ici, `dropna()` apres `pct_change()` supprime la premiere annee (sa variation est "
            "vide) : la ligne de cette annee n'existe plus. Lis les montants AVANT le `dropna`, "
            "ou ne fais pas de `dropna` sur le tableau des montants."
        )
    return hint


def generate_code(
    plan: AnalysisPlan,
    profiles: list[DatasetProfile],
    datasets: list[MountedDataset],
    *,
    client: LLMClient | None = None,
    critique: Critique | None = None,
    previous_code: str | None = None,
    previous_error: str | None = None,
    reference: CacheEntry | None = None,
) -> str:
    """Demande au LLM le code Python implementant le plan."""
    client = client or get_client()
    prompt = build_prompt(
        plan,
        profiles,
        datasets,
        critique=critique,
        previous_code=previous_code,
        previous_error=previous_error,
        reference=reference,
    )
    return widen_rates(
        ensure_imports(extract_python(client.complete(prompt, system=SYSTEM_PROMPT)))
    )


#: Alias d'usage : `pd.` sans `import pandas as pd` est l'oubli le plus frequent du generateur
#: (observe sur les CSV a `;` : il recopie `pd.read_csv(..., sep=';')` de la consigne).
_ALIASES = {"pd": "import pandas as pd", "np": "import numpy as np", "duckdb": "import duckdb"}


def ensure_imports(code: str) -> str:
    """Ajoute en tete les imports d'alias utilises mais jamais importes.

    Un oubli d'import coute un essai complet de la boucle (execution, critique, correction)
    pour une erreur qu'une regle fixe corrige sans risque.
    """
    missing = [
        line
        for alias, line in _ALIASES.items()
        if re.search(rf"\b{alias}\.", code)
        and not re.search(rf"\bas {alias}\b|^\s*import {alias}\b", code, re.M)
    ]
    return "\n".join([*missing, code]) if missing else code


_RATE_FORMAT = re.compile(
    r"\{([^{}:!]*(?:rate|taux|ratio|pct|percent|proportion|share)[^{}:!]*):\.[0-2]f\}", re.I
)


def widen_rates(code: str) -> str:
    """Affiche un taux avec 4 decimales au lieu de 0 a 2.

    `f"{telephone_subscription_rate:.2f}"` ecrit 0.05 pour 5,23 % : la synthese ne voit que ce
    texte et ne peut pas etre plus precise (cmp_bank_contact). Seuls les noms de variables de
    taux sont concernes ; le calcul n'est pas touche.
    """
    return _RATE_FORMAT.sub(r"{\1:.4f}", code)
