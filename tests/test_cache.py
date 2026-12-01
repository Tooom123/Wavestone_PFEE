"""Cache des reponses et reutilisation du code valide."""

from __future__ import annotations

from pathlib import Path

from agent_data import cache as c
from agent_data.config import Settings
from agent_data.graph import RunTrace, Stage1
from agent_data.pipeline import analyze
from agent_data.schemas import ExecutionResult
from tests.conftest import FakeLLM, FakeSandbox

CODE = "```python\nprint('ok')\n```"
ACCEPT = '{"is_satisfactory": true, "issues": []}'
Q = "Quelle région réalise le plus de ventes ?"


def _cache(tmp_path: Path, models: dict | None = None) -> c.AnswerCache:
    return c.AnswerCache(tmp_path / "cache.sqlite", models or {"coder": "qwen"})


def _store(cache: c.AnswerCache, scope: str, question: str = Q, code: str = "print(1)") -> None:
    cache.store(question, scope, plan={}, artifacts=[], synthesis="West.", code=code)


def test_normalisation() -> None:
    assert c.normalize("  Quelle RÉGION réalise le plus de ventes ?") == c.normalize(Q)


def test_question_identique_servie_sans_llm(tmp_path: Path, csv_ventes: Path) -> None:
    cache = _cache(tmp_path)
    scope = cache.scope([csv_ventes])
    _store(cache, scope)
    hit = cache.lookup("quelle region realise le PLUS de ventes", scope)
    assert hit is not None and hit.kind == "exacte" and hit.entry.synthesis == "West."
    assert cache.stats() == {"entrees": 1, "reponses_servies": 1}


def test_question_proche_confirmee_par_le_juge(tmp_path: Path, csv_ventes: Path) -> None:
    cache = _cache(tmp_path)
    scope = cache.scope([csv_ventes])
    _store(cache, scope)
    asked: list[tuple[str, str]] = []

    def judge(a: str, b: str) -> bool:
        asked.append((a, b))
        return True

    hit = cache.lookup("Quelle est la région qui réalise le plus de ventes ?", scope, judge)
    assert hit is not None and hit.kind == "similaire" and asked
    assert cache.lookup("Quelle région réalise le plus de ventes ?!", scope, lambda a, b: False)


def test_le_juge_peut_refuser(tmp_path: Path, csv_ventes: Path) -> None:
    cache = _cache(tmp_path)
    scope = cache.scope([csv_ventes])
    _store(cache, scope)
    assert cache.lookup("Quelle est la région qui réalise le plus de ventes ?", scope,
                        lambda a, b: False) is None  # fmt: skip


def test_sens_oppose_ou_autre_chiffre_jamais_soumis_au_juge(tmp_path: Path, csv_ventes) -> None:
    cache = _cache(tmp_path)
    scope = cache.scope([csv_ventes])
    _store(cache, scope, "Quelle région réalise le plus de ventes en 2012 ?")

    def judge(a: str, b: str) -> bool:
        raise AssertionError("le juge ne doit pas etre appele")

    assert cache.lookup("Quelle région réalise le moins de ventes en 2012 ?", scope, judge) is None
    assert cache.lookup("Quelle région réalise le plus de ventes en 2011 ?", scope, judge) is None


def test_fichier_ou_modeles_changes_invalident(tmp_path: Path, csv_ventes: Path) -> None:
    cache = _cache(tmp_path)
    before = cache.scope([csv_ventes])
    csv_ventes.write_text(csv_ventes.read_text() + "2012-09-01,clio,300,ouest\n")
    assert cache.scope([csv_ventes]) != before
    other = _cache(tmp_path, {"coder": "autre"})
    assert other.scope([csv_ventes]) != cache.scope([csv_ventes])


def test_code_d_une_question_proche(tmp_path: Path, csv_ventes: Path) -> None:
    cache = _cache(tmp_path)
    scope = cache.scope([csv_ventes])
    _store(cache, scope, "Chiffre d'affaires par région", code="ventes_par_region()")
    entry = cache.similar_code(["Quelle région a le plus gros chiffre d'affaires ?"], scope)
    assert entry is not None and entry.code == "ventes_par_region()"
    assert cache.similar_code(["Combien de clients seniors ?"], scope) is None


def test_juge_llm() -> None:
    assert c.llm_judge(FakeLLM(["OUI."]))("a", "b") is True
    assert c.llm_judge(FakeLLM(["Non, le sens differe"]))("a", "b") is False


# ---------------------------------------------------------------------------- pipeline


def _stage(tmp_path: Path, llm: FakeLLM, sandbox: FakeSandbox) -> Stage1:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        human_validation=False,
        cache_path=str(tmp_path / "cache.sqlite"),
    )
    return Stage1(settings=settings, client=llm, sandbox=sandbox)  # type: ignore[arg-type]


def test_deuxieme_question_identique_sans_recalcul(
    tmp_path: Path, csv_ventes: Path, plan_json: str, ok_result: ExecutionResult
) -> None:
    llm = FakeLLM([plan_json, CODE, ACCEPT, "Le CA progresse : 1."])
    sandbox = FakeSandbox([ok_result])
    stage = _stage(tmp_path, llm, sandbox)
    first, _ = analyze(Q, [csv_ventes], stage1=stage, trace=RunTrace())

    trace = RunTrace()
    second, state = analyze(Q.upper(), [csv_ventes], stage1=stage, trace=trace)
    assert second.synthesis == first.synthesis == "Le CA progresse : 1."
    assert len(sandbox.codes) == 1 and not llm.responses  # aucun nouvel appel
    assert state.iteration == 0 and any("cache" in e for e in trace.events)

    # Sans cache demande explicitement : recalcul.
    llm.responses += [plan_json, CODE, ACCEPT, "Recalcule : 1."]
    third, _ = analyze(Q, [csv_ventes], stage1=stage, use_cache=False)
    assert third.synthesis == "Recalcule : 1."


def test_le_code_valide_sert_d_exemple(
    tmp_path: Path, csv_ventes: Path, plan_json: str, ok_result: ExecutionResult
) -> None:
    llm = FakeLLM([plan_json, "```python\nreference_validee()\n```", ACCEPT, "Synthese : 1."])
    stage = _stage(tmp_path, llm, FakeSandbox([ok_result]))
    analyze("Les ventes sont-elles bonnes ?", [csv_ventes], stage1=stage)

    llm.responses += [plan_json, CODE, ACCEPT, "Autre synthese : 1."]  # 2012 : pas de juge
    trace = RunTrace()
    analyze("Les ventes sont-elles bonnes en 2012 ?", [csv_ventes], stage1=stage, trace=trace)
    code_prompt = next(p for p in llm.prompts[-4:] if "Produis le script" in p)
    assert "reference_validee()" in code_prompt
