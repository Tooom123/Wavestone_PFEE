"""Cache en tete de pipeline : ne pas recalculer une question deja posee.

Un run complet coute 50 a 90 s de GPU ; un decideur repose souvent la meme question, ou presque.
Deux niveaux, du plus sur au plus large :

1. **Reponse** : la meme question (a la casse, aux accents et a la ponctuation pres) sur le
   meme fichier et avec les memes modeles renvoie le rapport deja produit, sans aucun appel au
   LLM. Une question *proche* (memes mots pour l'essentiel) n'est servie qu'apres une
   confirmation par le LLM, et jamais si un mot de sens oppose (« plus » / « moins »), une
   negation ou un chiffre differe : « quelle region vend le plus ? » n'est pas « le moins ».
2. **Code** : sinon, le code valide d'une question proche sur le meme fichier est donne en
   exemple au generateur de code, qui l'adapte au lieu de repartir de zero.

L'empreinte du fichier (taille, date, debut et fin du contenu) invalide le cache quand les
donnees changent ; le nom des modeles et `CACHE_VERSION`, quand l'agent change. Le cache reste
sur le poste, comme les donnees (`CACHE_PATH`, vide pour le desactiver).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

#: A incrementer quand une correction change les reponses : une reponse fausse deja en cache
#: serait sinon resservie telle quelle (observe le 01/12 sur le run de 10 Go). Version 2 :
#: controles de la synthese du 01/12 (contexte, constats aux annees absentes, noms abreges).
CACHE_VERSION = 2
"""A incrementer quand un prompt ou le contrat d'artefacts change (reponses caduques)."""

#: Part de mots communs au-dela de laquelle deux questions sont candidates (indice de Jaccard).
SIMILARITY = 0.5

_STOPWORDS = set(
    [
        "le",
        "la",
        "les",
        "l",
        "un",
        "une",
        "des",
        "du",
        "de",
        "d",
        "au",
        "aux",
        "a",
        "et",
        "ou",
        "en",
        "dans",
        "par",
        "pour",
        "sur",
        "avec",
        "est",
        "sont",
        "ce",
        "cette",
        "ces",
        "qui",
        "que",
        "quoi",
        "quel",
        "quelle",
        "quels",
        "quelles",
        "y",
        "il",
        "elle",
        "on",
        "nous",
        "vous",
        "ils",
        "elles",
        "se",
        "sa",
        "son",
        "ses",
        "leur",
        "leurs",
        "donne",
        "donner",
        "montre",
        "montrer",
        "calcule",
        "calculer",
        "t",
        "combien",
        "est-ce",
        "quels",
    ]
)

#: Mots qui changent le sens d'une question proche : ils doivent etre identiques.
_POLARITY = set(
    [
        "plus",
        "moins",
        "max",
        "maximum",
        "maximale",
        "min",
        "minimum",
        "minimale",
        "haut",
        "bas",
        "eleve",
        "elevee",
        "faible",
        "fort",
        "forte",
        "meilleur",
        "meilleure",
        "meilleurs",
        "pire",
        "pires",
        "premier",
        "premiere",
        "premiers",
        "dernier",
        "derniere",
        "derniers",
        "hausse",
        "baisse",
        "augmente",
        "augmentation",
        "diminue",
        "diminution",
        "croissance",
        "decroissance",
        "top",
        "flop",
        "ne",
        "pas",
        "sans",
        "aucun",
        "jamais",
        "hors",
        "sauf",
        "moyenne",
        "mediane",
        "total",
        "somme",
        "taux",
        "nombre",
        "part",
        "ecart",
        "evolution",
        "correlation",
    ]
)


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", text)


def normalize(question: str) -> str:
    """La question sans casse, accents ni ponctuation : la cle exacte du cache."""
    return " ".join(_words(question))


def _content(question: str) -> set[str]:
    return {w for w in _words(question) if w not in _STOPWORDS}


def _signature(question: str) -> tuple[frozenset[str], frozenset[str]]:
    words = set(_words(question))
    return frozenset(words & _POLARITY), frozenset(w for w in words if w.isdigit())


def similarity(a: str, b: str) -> float:
    """Indice de Jaccard des mots porteurs de sens (0 : rien en commun, 1 : memes mots)."""
    wa, wb = _content(a), _content(b)
    return len(wa & wb) / len(wa | wb) if wa | wb else 1.0


def compatible(a: str, b: str) -> bool:
    """Deux questions proches ne sont comparables que si leur polarite et leurs chiffres
    sont identiques."""
    return _signature(a) == _signature(b)


def fingerprint(paths: Sequence[Path | str]) -> str:
    """Empreinte des fichiers : taille, date de modification, debut et fin du contenu.

    Lire tout un fichier de plusieurs Go pour le hacher couterait plus que le cache ne fait
    gagner ; le debut et la fin, avec la taille et la date, suffisent a detecter un fichier
    remplace ou complete.
    """
    h = hashlib.sha256()
    for p in sorted(Path(x) for x in paths):
        stat = p.stat()
        h.update(f"{p.name}|{stat.st_size}|{stat.st_mtime_ns}|".encode())
        with p.open("rb") as fh:
            h.update(fh.read(1 << 20))
            if stat.st_size > 1 << 20:
                fh.seek(-(1 << 20), 2)
                h.update(fh.read())
    return h.hexdigest()[:32]


@dataclass(frozen=True)
class CacheEntry:
    question: str
    plan: dict
    artifacts: list[dict]
    synthesis: str
    code: str
    created_at: float


@dataclass(frozen=True)
class CacheHit:
    kind: str  # "exacte" | "similaire"
    entry: CacheEntry
    similarity: float


#: Juge des questions proches : (nouvelle question, question en cache) -> meme demande ?
Judge = Callable[[str, str], bool]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL,          -- empreinte des fichiers + modeles + version
    normalized TEXT NOT NULL,
    question TEXT NOT NULL,
    plan TEXT NOT NULL,
    artifacts TEXT NOT NULL,
    synthesis TEXT NOT NULL,
    code TEXT NOT NULL,
    created_at REAL NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0,
    UNIQUE (scope, normalized)
);
"""


class AnswerCache:
    """Reponses et code valides, par fichier de donnees et par jeu de modeles."""

    def __init__(self, path: Path | str, models: dict[str, str]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._models = json.dumps(models, sort_keys=True)
        with self._db() as db:
            db.executescript(_SCHEMA)

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def scope(self, paths: Sequence[Path | str]) -> str:
        raw = f"{fingerprint(paths)}|{self._models}|{CACHE_VERSION}"
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    def _rows(self, scope: str) -> list[tuple]:
        with self._db() as db:
            return db.execute(
                "SELECT id, normalized, question, plan, artifacts, synthesis, code, created_at "
                "FROM answers WHERE scope = ? ORDER BY created_at DESC",
                (scope,),
            ).fetchall()

    @staticmethod
    def _entry(row: tuple) -> CacheEntry:
        _, _, question, plan, artifacts, synthesis, code, created = row
        return CacheEntry(
            question, json.loads(plan), json.loads(artifacts), synthesis, code, created
        )

    def _hit(self, row_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE answers SET hits = hits + 1 WHERE id = ?", (row_id,))

    def lookup(self, question: str, scope: str, judge: Judge | None = None) -> CacheHit | None:
        """La reponse deja produite pour cette question, ou pour une question equivalente."""
        rows = self._rows(scope)
        key = normalize(question)
        for row in rows:
            if row[1] == key:
                self._hit(row[0])
                return CacheHit("exacte", self._entry(row), 1.0)
        if judge is None:
            return None
        candidates = sorted(
            ((similarity(question, row[2]), row) for row in rows if compatible(question, row[2])),
            key=lambda c: c[0],
            reverse=True,
        )
        for score, row in candidates[:2]:
            if score >= SIMILARITY and judge(question, row[2]):
                self._hit(row[0])
                return CacheHit("similaire", self._entry(row), round(score, 2))
        return None

    def similar_code(self, queries: Sequence[str], scope: str) -> CacheEntry | None:
        """Le code valide de l'analyse la plus proche, sur les memes fichiers.

        La proximite compare la question et sa reformulation par le planificateur a celles
        des analyses en cache : deux formulations differentes d'un meme calcul se retrouvent.
        """
        best: tuple[float, tuple] | None = None
        for row in self._rows(scope):
            if not row[6]:
                continue
            known = [row[2], json.loads(row[3]).get("restated_question", "")]
            score = max(similarity(q, k) for q in queries if q for k in known if k)
            if best is None or score > best[0]:
                best = (score, row)
        if best is None or best[0] < SIMILARITY / 2:
            return None
        return self._entry(best[1])

    def store(
        self,
        question: str,
        scope: str,
        *,
        plan: dict,
        artifacts: list[dict],
        synthesis: str,
        code: str,
    ) -> None:
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO answers "
                "(scope, normalized, question, plan, artifacts, synthesis, code, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    scope,
                    normalize(question),
                    question,
                    json.dumps(plan, ensure_ascii=False),
                    json.dumps(artifacts, ensure_ascii=False),
                    synthesis,
                    code,
                    time.time(),
                ),
            )

    def stats(self) -> dict[str, int]:
        with self._db() as db:
            entries, hits = db.execute(
                "SELECT count(*), coalesce(sum(hits), 0) FROM answers"
            ).fetchone()
        return {"entrees": entries, "reponses_servies": hits}

    def clear(self) -> int:
        with self._db() as db:
            return db.execute("DELETE FROM answers").rowcount


_JUDGE_PROMPT = """Deux questions sont posees sur le meme fichier de donnees.
A : {a}
B : {b}
Demandent-elles exactement le meme calcul (meme indicateur, memes groupes, meme periode, meme \
sens) ? Une reformulation est la meme demande ; un autre indicateur, un autre groupe ou le sens \
inverse ne l'est pas. Reponds par un seul mot : OUI ou NON."""


def llm_judge(client) -> Judge:  # noqa: ANN001 - LLMClient, importe paresseusement
    """Confirme par le LLM que deux questions proches demandent la meme chose."""

    def judge(new: str, cached: str) -> bool:
        reply = client.complete(_JUDGE_PROMPT.format(a=new, b=cached))
        return _words(reply)[:1] == ["oui"]

    return judge
