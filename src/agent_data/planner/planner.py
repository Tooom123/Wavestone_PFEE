"""Planificateur : question metier + profil -> plan d'analyse structure.

C'est la piece qui porte la valeur du systeme. La difficulte n'est pas le ML mais la
**traduction d'une question metier en question statistique bien posee** : « la qualite des
ventes est-elle bonne ? » n'a pas de definition. Le plan doit donc expliciter la
reformulation retenue et les hypotheses prises, pour qu'elles soient discutables.
"""

from __future__ import annotations

import re

from agent_data.llm import LLMClient, get_client
from agent_data.llm.parsing import extract_json
from agent_data.polarity import words
from agent_data.schemas import AnalysisPlan, DatasetProfile

SYSTEM_PROMPT = """Tu es analyste de donnees senior. Tu traduis une question metier, \
souvent vague, en une demarche d'analyse statistique precise et realisable.

Regles :
- Tu ne vois JAMAIS les donnees brutes, seulement leur profil (schema, types, statistiques).
- Tu n'utilises que des colonnes presentes dans le profil fourni.
- Avant tout, tu verifies que les donnees permettent de repondre : la question porte-t-elle \
sur une information presente (une colonne, une periode couverte par les dates) ? Si ce \
n'est pas le cas, tu ne cherches pas d'indicateur de substitution : tu mets \
"answerable" a false et tu dis ce qui manque.
- Pour comparer des groupes, une etape calcule l'indicateur (taux, moyenne) de chaque \
groupe, pas seulement un test ou un coefficient.
- Quand la question est ambigue, tu choisis une definition mesurable et tu l'ecris \
explicitement dans les hypotheses.
- Tu reponds UNIQUEMENT par un objet JSON valide, sans commentaire autour."""

_QUALITY = re.compile(r"doublon|en double|manquant|non renseign|pas renseign|inconnu")
_QUALITY_NOTE = """

Attention : une question sur la qualite des donnees (doublons, valeurs manquantes, inconnues) \
est toujours realisable. Le profil ne montre pas ces defauts, mais le code les calcule sur le \
fichier complet. Reponds avec "answerable": true et un plan de calcul."""

_TEMPLATE = """Question metier posee par un decideur :
{question}

Profil des donnees disponibles :
{profiles}

Produis un plan d'analyse au format JSON strict :
{{
  "question": "<la question metier, telle quelle>",
  "restated_question": "<la meme question reformulee en question statistique precise>",
  "assumptions": ["<definition retenue pour chaque terme ambigu>"],
  "datasets": [{dataset_names}],
  "answerable": true,
  "unanswerable_reason": "<si answerable est false : l'information absente des donnees>",
  "steps": [
    {{
      "id": "s1",
      "goal": "<ce que l'etape etablit, en une phrase>",
      "method": "<methode statistique ou ML>",
      "columns": ["<colonnes du profil>"],
      "rationale": "<en quoi cela repond a la question metier>"
    }}
  ]
}}

Entre 2 et {max_steps} etapes. Chaque colonne citee doit exister dans le profil.
Si les donnees ne permettent pas de repondre : "answerable": false et "steps": []."""


def render_profile(profile: DatasetProfile) -> str:
    """Rend un profil sous forme compacte pour le prompt.

    Format textuel plutot que JSON brut : a contenu egal il consomme nettement moins de
    tokens, ce qui compte avec un modele local a fenetre limitee.
    """
    size = f", {profile.size_mb:.0f} Mo" if profile.size_mb >= 1 else ""
    lines = [
        f"Dataset '{profile.name}' — {profile.row_count} lignes, {len(profile.columns)} colonnes"
        + size
    ]
    for col in profile.columns:
        parts = [f"  - {col.name} ({col.kind.value}, {col.dtype})"]
        if col.null_ratio:
            parts.append(f"nulls={col.null_ratio:.1%}")
        parts.append(f"distinctes={col.unique_count}")
        if col.stats and col.stats.min is not None:
            middle = (
                f"med={col.stats.median:.4g}"
                if col.stats.median is not None
                else f"moy={col.stats.mean:.4g}"  # gros fichier : pas de quantile (profiler.py)
            )
            parts.append(f"min={col.stats.min:.4g} {middle} max={col.stats.max:.4g}")
        if col.top_values:
            parts.append(f"valeurs={col.top_values[:5]}")
        if col.date_range:
            parts.append(f"du {col.date_range[0]} au {col.date_range[1]}")
        lines.append(", ".join(parts))
    return "\n".join(lines)


_GENERAL = {"tous", "toutes", "total", "totale", "ensemble", "all"}

_SIBLINGS_NOTE = """

Attention, colonnes proches : {pairs}. La premiere de chaque paire porte sur toutes les \
observations, la seconde sur un sous-ensemble. N'utilise la seconde que si la question nomme \
ce sous-ensemble ; sinon, utilise la premiere et dis-le dans les hypotheses. Par exemple, \
« {prefix} » sans autre precision designe « {general} »."""


def sibling_columns(profiles: list[DatasetProfile]) -> list[tuple[str, str]]:
    """Paires (mesure generale, mesure restreinte) d'une meme grandeur.

    Le jeu SNCF a « Retard moyen de tous les trains a l'arrivee » et « Retard moyen des trains
    en retard a l'arrivee » : meme debut, meme fin, l'une sur tous les trains. Le planificateur
    prenait la restreinte pour « le retard moyen » (cmp_tgv_service, rel_tgv_duree).
    """
    pairs: list[tuple[str, str]] = []
    for profile in profiles:
        groups: dict[tuple[str, ...], list[str]] = {}
        for col in profile.columns:
            if col.kind != "numeric":
                continue
            tokens = words(col.name).split()
            if len(tokens) >= 5:
                groups.setdefault((*tokens[:2], *tokens[-2:]), []).append(col.name)
        for names in groups.values():
            general = [n for n in names if set(words(n).split()) & _GENERAL]
            if len(general) == 1 and len(names) > 1:
                pairs += [(general[0], other) for other in names if other != general[0]]
    return pairs


def build_prompt(question: str, profiles: list[DatasetProfile], *, max_steps: int = 5) -> str:
    """Construit le prompt du planificateur.

    La note sur les colonnes proches n'est ajoutee qu'aux jeux qui en ont : une consigne
    ajoutee a tous les prompts deplacait des plans sans rapport (docs/eval/README.md).
    """
    names = ", ".join(f'"{p.name}"' for p in profiles)
    prompt = _TEMPLATE.format(
        question=question,
        profiles="\n\n".join(render_profile(p) for p in profiles),
        dataset_names=names,
        max_steps=max_steps,
    )
    pairs = sibling_columns(profiles)
    if pairs:
        listed = " ; ".join(f"« {a} » / « {b} »" for a, b in pairs)
        general, restricted = pairs[-1]
        common = []
        for x, y in zip(general.split(), restricted.split(), strict=False):
            if x != y:
                break
            common.append(x)
        prefix = " ".join(common).lower() or general
        prompt += _SIBLINGS_NOTE.format(pairs=listed, prefix=prefix, general=general)
    return prompt


def plan_analysis(
    question: str,
    profiles: list[DatasetProfile],
    *,
    client: LLMClient | None = None,
    max_steps: int = 5,
    dropped: list[str] | None = None,
) -> AnalysisPlan:
    """Demande un plan d'analyse au LLM et le valide.

    Les colonnes inventees par le modele (hallucinations) sont retirees : le code genere
    ensuite planterait dessus, autant les filtrer au plus tot. Elles sont ajoutees a
    `dropped` quand la liste est fournie, pour le suivi des garde-fous.
    """
    if not profiles:
        raise ValueError("Au moins un profil de dataset est requis pour planifier.")

    client = client or get_client()
    prompt = build_prompt(question, profiles, max_steps=max_steps)
    raw = client.complete(prompt, system=SYSTEM_PROMPT)
    payload = extract_json(raw)
    if payload.get("answerable") is False and _QUALITY.search(question.lower()):
        # Un refus sur une question de qualite des donnees est presque toujours a tort : le
        # profil ne montre pas les doublons, mais le code les calcule. Consigne envoyee a ces
        # seules questions : l'ajouter au prompt de toutes deplacait les autres plans.
        payload = extract_json(client.complete(prompt + _QUALITY_NOTE, system=SYSTEM_PROMPT))

    # setdefault ne suffit pas : un modele local ecrit parfois la cle avec null (observe sur une
    # question refusee, `sec_passwd`), et la validation echouait sur tout le run.
    payload["question"] = payload.get("question") or question
    payload["restated_question"] = payload.get("restated_question") or question
    payload.setdefault("datasets", [p.name for p in profiles])
    # Les modeles locaux ecrivent parfois null ou "false" : on normalise avant validation.
    answerable = payload.get("answerable", True)
    if isinstance(answerable, str):
        answerable = answerable.strip().lower() not in ("false", "non", "no", "0")
    payload["answerable"] = answerable is not False
    payload["unanswerable_reason"] = str(payload.get("unanswerable_reason") or "")
    if not payload["answerable"]:
        payload["steps"] = []
    plan = AnalysisPlan.model_validate(payload)
    return _drop_unknown_columns(plan, profiles, dropped)


def _drop_unknown_columns(
    plan: AnalysisPlan, profiles: list[DatasetProfile], dropped: list[str] | None = None
) -> AnalysisPlan:
    """Retire des etapes les colonnes absentes des profils."""
    known = {col.name for profile in profiles for col in profile.columns}
    for step in plan.steps:
        if dropped is not None:
            dropped += [c for c in step.columns if c not in known]
        step.columns = [c for c in step.columns if c in known]
    return plan
