# Fine-tuning : démarche

Réunion du 17/11 : *poursuivre le fine-tuning, en gardant la maintenabilité et les coûts en vue
d'une mise à l'échelle jusqu'à 10 Go de données.* Ce document fixe la démarche et les outils
déjà en place. Aucun modèle n'a encore été entraîné.

## Quel rôle spécialiser

| Rôle | Ce qui échoue aujourd'hui | Fine-tuning ? |
|---|---|---|
| Générateur de code (`qwen2.5-coder:14b`) | Code en erreur à corriger, boucle épuisée sans résultat (`cmp_seniors`), constats aux chiffres faux (`cmp_contrat`) | **Oui, en premier** : la tâche est étroite (Python ou DuckDB, contrat d'artefacts fixe), et un bon exemple se vérifie automatiquement |
| Synthèse (`gemma4:e4b`) | Chiffres absents des résultats | Non : le contrôle de fidélité déterministe (`docs/garde-fous.md`) le traite sans entraînement |
| Planificateur | Décisions de faisabilité : 24/24 | Non |
| Critique | Pas de défaut mesuré | Non |

**Lien avec les 10 Go.** Le LLM ne voit que le profil des données : un modèle spécialisé ne coûte
pas plus cher sur 10 Go que sur 10 Mo. Ce qui change avec le volume, c'est le code attendu :
agréger avec DuckDB sans charger le fichier (`docs/scalabilite.md`). Le jeu d'entraînement doit
donc contenir des prompts « fichier volumineux », pour que le modèle adopte DuckDB sans
dépendre de la seule consigne du prompt.

## Les données : des exemples vérifiés automatiquement

Un exemple = le prompt exact du générateur de code (plan, profil, contrat) et un code **validé**.
`scripts/finetune_data.py` les exporte au format « messages » (TRL, Unsloth, Axolotl) depuis :

1. les questions du golden dataset **réussies** : `scripts/run_golden.py` enregistre désormais
   le plan et le code de chaque réponse ;
2. le cache des réponses (`docs/cache.md`) : les analyses acceptées par la critique en usage réel.

20 questions ne suffisent pas : il faut quelques centaines d'exemples. La source principale, ce
sont des **paraphrases du golden dataset** (`scripts/finetune_collect.py`) : chaque question
réalisable est reformulée par le planificateur (10 variantes, mêmes chiffres), l'agent y répond,
et seuls les codes dont le résultat contient les faits attendus sont gardés. La vérité terrain
ne change pas avec la formulation, c'est ce qui rend la vérification gratuite. La collecte
reprend où elle s'est arrêtée : elle peut tourner une nuit, en plusieurs fois.

**Pas de fuite vers l'évaluation.** Entraîner sur des paraphrases du golden puis évaluer sur le
golden mesurerait la mémoire du modèle. Découpage : la collecte ne porte que sur `telco_churn` et
`superstore` ; `personality` reste réservé à l'évaluation, avec des questions nouvelles
rédigées après l'entraînement.

## Entraînement et mise en service

1. **QLoRA** (adaptateur basse précision) sur `Qwen2.5-Coder-7B-Instruct` : il tient dans les
   12 Go de la RTX 4070 SUPER. La variante 14B, celle de l'agent, est à la limite de la mémoire
   en 4 bits : à tester, ou à entraîner sur un GPU loué (`docs/finops/`, section 3).
2. Fusion de l'adaptateur, conversion GGUF, `ollama create agent-data-coder -f Modelfile`.
3. **Adoption conditionnelle**, par l'outillage déjà en place (`docs/modeles.md`) :
   `scripts/upgrade_model.py --role coder --model agent-data-coder` rejoue le golden
   dataset et n'adopte le modèle que si aucune catégorie ne régresse ; `models.lock.json` en
   fige ensuite l'empreinte.

## Coûts et maintenance (ESTIMÉS, à mesurer au premier entraînement)

| Poste | Ordre de grandeur |
|---|---|
| Générer les données : 150 reformulations à environ 55 s (mesuré sur l'essai du 01/12) | ~2 h 30 de GPU, environ 0,15 € d'électricité (≈ 340 W à 0,16 €/kWh) |
| Entraîner (QLoRA 7B, quelques centaines d'exemples, RTX 4070 SUPER) | 1 à 2 h de GPU, ESTIMÉ |
| Évaluer et adopter (golden dataset complet) | ~21 min de calcul (`docs/modeles.md`) |
| Relire les exemples et les résultats | quelques heures d'ingénieur, HYPOTHÈSE : le vrai coût |

Un modèle spécialisé ajoute une **charge de maintenance** : à chaque nouvelle version du modèle
de base, il faut rejouer l'entraînement et l'évaluation. C'est la raison d'automatiser la
chaîne (données → entraînement → golden → verrou) avant de l'utiliser, et de ne l'adopter que
si le gain mesuré sur le golden le justifie.

## État au 01/12/2026

- Fait : collecte (`scripts/finetune_collect.py`), export des exemples
  (`scripts/finetune_data.py`), plan et code enregistrés par `run_golden.py`, adoption
  conditionnelle (`upgrade_model.py`), juge d'évaluation comparé (`docs/eval/juges.md`).
- Essai de collecte : 3 questions, 3 reformulations chacune, 9 réponses justes sur 9, environ
  55 s par reformulation. Avec les 15 questions réussies du golden sur les deux jeux
  d'entraînement : **24 exemples**. Une reformulation peut glisser de sens (« performance en
  matière de rétention » pour « taux de résiliation ») : la vérification par les faits attendus
  la garde si le calcul reste le même, à relire avant l'entraînement.
- À faire : la collecte complète (15 questions × 10 reformulations, environ 2 h 30 de GPU),
  le premier entraînement QLoRA, la mesure du gain.
