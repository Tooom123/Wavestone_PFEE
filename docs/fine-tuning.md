# Fine-tuning : démarche

Réunion du 17/11 : *poursuivre le fine-tuning, en gardant la maintenabilité et les coûts en vue
d'une mise à l'échelle jusqu'à 10 Go de données.* Ce document fixe la démarche et les outils
déjà en place. Aucun modèle n'a encore été entraîné.

## Quel rôle spécialiser

| Rôle | Ce qui échoue aujourd'hui | Fine-tuning ? |
|---|---|---|
| Générateur de code (`qwen2.5-coder:14b`) | Code en erreur à corriger, boucle épuisée sans résultat (`cmp_seniors`), constats aux chiffres faux (`cmp_contrat`) | **Oui, en premier** : la tâche est étroite (Python ou DuckDB, contrat d'artefacts fixe), et un bon exemple se vérifie automatiquement |
| Synthèse (`gemma4:e4b`) | Chiffres absents des résultats | Non : le contrôle de fidélité déterministe (`docs/garde-fous.md`) le traite sans entraînement |
| Planificateur | Décisions de faisabilité justes sur les 24 questions d'origine ; refus à tort d'une question sur les doublons (corrigé par une consigne, 01/12) | Non |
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
golden mesurerait la mémoire du modèle. Découpage : la collecte ne porte que sur `telco_churn`,
`superstore` et `bank_marketing` ; `personality` et `tgv_regularite` restent réservés à
l'évaluation.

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
| Générer les données : 173 reformulations à environ 75 s | 3 h 40 de GPU, MESURÉ le 01/12 ; environ 0,20 € d'électricité (≈ 340 W à 0,16 €/kWh) |
| Entraîner (QLoRA 3B, 155 exemples, 3 époques, RTX 4070 SUPER) | 10 min, 6,9 Go de mémoire GPU, MESURÉ le 01/12 ; le 7B : de l'ordre de 30 min, ESTIMÉ |
| Évaluer et adopter (golden dataset complet) | ~1 h de calcul par passage (`docs/modeles.md`) |
| Relire les exemples et les résultats | quelques heures d'ingénieur, HYPOTHÈSE : le vrai coût |

Un modèle spécialisé ajoute une **charge de maintenance** : à chaque nouvelle version du modèle
de base, il faut rejouer l'entraînement et l'évaluation. C'est la raison d'automatiser la
chaîne (données → entraînement → golden → verrou) avant de l'utiliser, et de ne l'adopter que
si le gain mesuré sur le golden le justifie.

## État au 01/12/2026

**Collecte complète.** 28 questions des trois jeux d'entraînement (telco, superstore, banque),
6 reformulations chacune : 173 traitées, **129 gardées** (faits attendus retrouvés), soit avec
les 26 questions réussies du golden **155 exemples**. Environ 75 s par reformulation, 3 h 40 au
total. Les reformulations rejetées sont surtout celles qui glissent de sens (« le meilleur mois »
devenu « le mois le plus actif ») : la vérification par les faits les écarte d'elle-même.

**Premier entraînement QLoRA** (détail : [`fine-tuning-resultats.md`](fine-tuning-resultats.md)).
Sur `Qwen2.5-Coder-3B-Instruct` en 4 bits : 3 époques en 10 min sur la RTX 4070 SUPER, 6,9 Go de
mémoire GPU au pic. Évalué sur 14 questions de deux jeux jamais vus, un seul essai, sans boucle :

| | Code juste (faits retrouvés) |
|---|---|
| 3B de base | 5/14 |
| 3B + adaptateur | **7/14** |

Le gain vient de `personality` (4/7 → 7/7), un jeu au format proche des jeux d'entraînement.
Sur `tgv_regularite` (0/7 pour les deux) les échecs tiennent au format français, absent de
l'entraînement : apostrophes dans les en-têtes (`'Gare d'arrivée'` casse la chaîne) et mois
stockés en texte (`2018-01`). Un modèle spécialisé n'apprend que ce qu'il a vu : la collecte doit
couvrir les formats des clients. Ces deux erreurs ont aussi reçu une consigne et un indice
déterministes dans l'agent (`docs/garde-fous.md`).

**Pourquoi le 3B et pas le 7B.** Le 7B demande environ 5 Go de modèle quantifié en plus de 5 Go
d'environnement (torch, CUDA) : le disque du poste n'avait que 13 Go libres. Le 3B valide la
chaîne complète (données → entraînement → évaluation dans le sandbox) ; le 7B se fait de la
même façon sur un poste mieux doté ou un GPU loué (`docs/finops/`, section 3).

**Ce qui manque pour adopter un modèle entraîné.** Fusionner l'adaptateur, le convertir en
GGUF pour Ollama, puis le faire passer par `upgrade_model.py --role coder` (le golden complet,
avec la boucle de correction). Tant que le 3B entraîné n'atteint pas le 14B de l'agent, il
n'y a rien à adopter : la valeur de ce premier essai est la chaîne et la mesure.

```bash
uv run python scripts/finetune_collect.py --variantes 6          # collecte (~3 h 40)
uv run python scripts/finetune_data.py                           # export des exemples
uv run python scripts/finetune_data.py --evaluation              # questions réservées
uv venv .agent_data/qlora-venv --python 3.12
VIRTUAL_ENV=.agent_data/qlora-venv uv pip install torch==2.5.1 transformers==4.46.3 \
    peft==0.13.2 trl==0.12.2 bitsandbytes==0.45.0 accelerate==1.1.1 datasets==3.1.0
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py                    # entraînement
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --generation-seule # génération
uv run python scripts/finetune_eval.py                           # sandbox et rapport
```
