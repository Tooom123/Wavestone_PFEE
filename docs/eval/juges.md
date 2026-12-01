# LLM-as-a-judge : Qwen généraliste contre Qwen spécialisé code

> Généré par `scripts/judge_compare.py` le 2026-12-01. Verdict de référence : les métriques déterministes du golden dataset.

Jeu de test : 35 réponses (13 en échec, 22 justes) : les 24 vraies réponses du golden dataset et, pour chaque réponse juste qui contient un chiffre attendu, une copie où ce chiffre est faussé de +37 %. Notes RAGAS 0.4.3, juge local via Ollama. Une réponse est signalée si `answer_accuracy` ≤ 0.25 (concordance avec la réponse de référence) ou `faithfulness` < 0.5 (appui sur les résultats).

| Juge | Note | Échecs détectés | Fausses alertes | Sans note | Durée |
|---|---|---|---|---|---|
| `qwen2.5:14b` | `answer_accuracy` | 6 / 13 | 0 / 22 | 0 | 19 min |
| `qwen2.5:14b` | `faithfulness` | 3 / 13 | 2 / 22 | 0 | 19 min |
| `qwen2.5-coder:14b` | `answer_accuracy` | 6 / 13 | 0 / 22 | 0 | 16 min |
| `qwen2.5-coder:14b` | `faithfulness` | 2 / 13 | 1 / 22 | 0 | 16 min |
| `qwen2.5-coder:14b` | Langfuse + LangChain `concordance` | 2 / 13 | 1 / 22 | 0 | 2 min |
| `qwen2.5-coder:14b` | Langfuse + LangChain `fidelite` | 2 / 13 | 2 / 22 | 0 | 2 min |
