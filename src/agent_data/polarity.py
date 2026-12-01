"""Le sens (oui/non) d'une question fermee et de la premiere phrase d'une reponse.

Partage par le garde-fou de la synthese (`rendering/synthesis.py`), qui compare ce sens a la
reponse que donnent les chiffres, et par le golden dataset (`eval/metrics.py`), qui le compare
a la verite terrain. Regles deterministes, sans LLM :

- un « Oui » ou un « Non » en tete de reponse fait foi ;
- sinon, une negation (« le profit de 2012 n'est pas superieur ») vaut non, et une
  affirmation (« les seniors resilient davantage ») vaut oui ;
- une negation dans une relative (« les clients qui n'ont pas d'enfants ») ne nie pas la
  conclusion.
"""

from __future__ import annotations

import re
import unicodedata

_NEGATION = re.compile(
    r" (?<!qui )(?<!qu )(?<!sans )(ne|n) (?:\w+ ){0,3}?(pas|jamais|aucun|aucune|guere|nullement) "
)
_SENTENCE_END = re.compile(r"(?<!\d)[.!?;:](?!\d)|\n")

_OPEN_WORDS = ("quel", "quelle", "quels", "quelles", "combien", "comment", "pourquoi", "ou",
               "qui", "que", "quand", "lequel", "laquelle", "lesquels", "affiche", "liste",
               "donne", "montre", "calcule")  # fmt: skip
_INTERROGATIVES = {"quel", "quelle", "quels", "quelles", "combien", "comment", "pourquoi",
                   "lequel", "laquelle", "lesquels", "lesquelles", "quand"}  # fmt: skip
_INVERSION = re.compile(r"-(t-)?(il|elle|on|ils|elles)\b|\best-ce qu")


def words(text: str) -> str:
    """Minuscules, sans accents, mots separes par une espace, bordee d'espaces."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "


def first_sentence(text: str) -> str:
    """La premiere phrase (ou proposition, jusqu'au premier « ; » ou « : »)."""
    stripped = text.strip()
    return _SENTENCE_END.split(stripped, maxsplit=1)[0] if stripped else ""


def is_explicit(text: str) -> bool:
    """Vrai si la premiere phrase commence par oui/non ou contient une negation."""
    head = words(first_sentence(text))
    return head.startswith((" oui ", " non ")) or bool(_NEGATION.search(head))


def polarity(text: str) -> str:
    """« oui » ou « non » : le sens de la premiere phrase d'une reponse."""
    head = words(first_sentence(text))
    if head.startswith(" oui "):
        return "oui"
    if head.startswith(" non "):
        return "non"
    return "non" if _NEGATION.search(head) else "oui"


def is_closed_question(question: str) -> bool:
    """Vrai pour une question qui appelle oui ou non (« les seniors resilient-ils davantage ? »).

    Une question ouverte a un mot interrogatif avant le verbe (« quel », « combien »,
    « sur quelle categorie... depensent-ils »).
    """
    text = unicodedata.normalize("NFKD", question).encode("ascii", "ignore").decode().lower()
    inversion = _INVERSION.search(text)
    if inversion is None:
        return False
    before = re.findall(r"[a-z]+", text[: inversion.start()])
    return bool(before) and before[0] not in _OPEN_WORDS and not set(before) & _INTERROGATIVES
