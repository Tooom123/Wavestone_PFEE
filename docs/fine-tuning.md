# Fine-tuning : démarche

Réunion du 17/11 : *poursuivre le fine-tuning, en gardant la maintenabilité et les coûts en vue
d'une mise à l'échelle jusqu'à 10 Go de données.* Ce document fixe la démarche, les outils
en place et les résultats des entraînements (3B, 7B et 14B, section « État au 07/12/2026 »).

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

1. **QLoRA** (adaptateur basse précision) sur `Qwen2.5-Coder` 3B, 7B ou 14B, en 4 bits. Le 3B
   et le 7B tiennent tels quels dans les 12 Go de la RTX 4070 SUPER. Le 14B, celui de l'agent,
   n'y tient qu'avec quatre économies (`--base 14b` les active) : la table des mots reste en
   RAM, la couche de sortie est compressée en 4 bits, la perte n'est calculée que sur le code
   de la réponse, l'optimiseur passe en 8 bits. Pic mesuré : 10,7 Go. Sans ces économies, il
   faudrait un GPU loué (`docs/finops/`, section 3).
2. Fusion de l'adaptateur, conversion GGUF, `ollama create agent-data-coder -f Modelfile`.
3. **Adoption conditionnelle**, par l'outillage déjà en place (`docs/modeles.md`) :
   `scripts/upgrade_model.py --role coder --model agent-data-coder` rejoue le golden
   dataset et n'adopte le modèle que si aucune catégorie ne régresse ; `models.lock.json` en
   fige ensuite l'empreinte.

## Coûts et maintenance

| Poste | Ordre de grandeur |
|---|---|
| Générer les données : 173 reformulations à environ 75 s | 3 h 40 de GPU, MESURÉ le 01/12 ; environ 0,20 € d'électricité (≈ 340 W à 0,16 €/kWh) |
| Entraîner (QLoRA, 155 exemples, 3 époques, RTX 4070 SUPER) | 3B : 10 min, 6,9 Go ; 7B : 20 min, 10,8 Go ; 14B : 29 min, 10,7 Go. MESURÉ (01/12 au 07/12) |
| Générer et noter les 14 questions réservées (base et adapté) | 14B : ~45 min de GPU, MESURÉ le 07/12 |
| Évaluer et adopter (golden dataset complet) | ~1 h de calcul par passage (`docs/modeles.md`) |
| Relire les exemples et les résultats | quelques heures d'ingénieur, HYPOTHÈSE : le vrai coût |

Un modèle spécialisé ajoute une **charge de maintenance** : à chaque nouvelle version du modèle
de base, il faut rejouer l'entraînement et l'évaluation. C'est la raison d'automatiser la
chaîne (données → entraînement → golden → verrou) avant de l'utiliser, et de ne l'adopter que
si le gain mesuré sur le golden le justifie.

## État au 07/12/2026

**Collecte complète.** 28 questions des trois jeux d'entraînement (telco, superstore, banque),
6 reformulations chacune : 173 traitées, **129 gardées** (faits attendus retrouvés), soit avec
les 26 questions réussies du golden **155 exemples**. Environ 75 s par reformulation, 3 h 40 au
total. Les reformulations rejetées sont surtout celles qui glissent de sens (« le meilleur mois »
devenu « le mois le plus actif ») : la vérification par les faits les écarte d'elle-même.

**Entraînements QLoRA, 3B, 7B puis 14B** (détail : [`fine-tuning-resultats.md`](fine-tuning-resultats.md)).
Même chaîne, mêmes 155 exemples, 3 époques, modèles en 4 bits sur la RTX 4070 SUPER : le 3B en
10 min (6,9 Go de mémoire GPU au pic), le 7B en 20 min (10,8 Go), le 14B en 29 min (10,7 Go,
avec les économies de mémoire ci-dessus). Évalués sur 14 questions de deux
jeux jamais vus à l'entraînement, un seul essai, sans boucle de correction, à côté du générateur
de l'agent (`qwen2.5-coder:14b`) sur les mêmes prompts. Chaque code reçoit les corrections
automatiques de l'agent (imports oubliés, décimales des taux) : sans elles, le 14B perdait 6
questions sur un `import pandas` oublié, ce que l'agent corrige en production.

| Modèle | Code juste (tous les faits retrouvés) |
|---|---|
| 3B de base | 5/14 |
| 3B + QLoRA | 7/14 |
| 7B de base | 10/14 |
| 7B + QLoRA | 9/14 |
| 14B de base | 11/14 |
| 14B + QLoRA | 11/14 |
| `qwen2.5-coder:14b` (production, via Ollama) | 10/14 |

**Lecture.**
- **Le fine-tuning aide le petit modèle, pas les plus grands.** Le 3B gagne 2 questions, toutes
  sur `personality`, au format proche des jeux d'entraînement. Le 7B en perd une, le 14B fait
  exactement jeu égal (11/14 avant et après, mêmes questions réussies) : sur 14 questions, ces
  écarts ne sont pas significatifs, mais il n'y a aucun gain à défendre.
- **Le 14B de base (11/14) et celui de production (10/14) sont le même modèle**, compressé
  différemment (4 bits bitsandbytes contre Q4_K_M d'Ollama). Ils ne diffèrent que sur
  `cls_depense` : une question d'écart, c'est l'ordre de grandeur du bruit de cet essai.
- **Le 7B de base fait jeu égal avec le 14B de production** sur cet essai unique (10/14 chacun),
  pour moitié moins de mémoire GPU (~4,7 Go contre ~9 Go en Q4). **Mais pas dans l'agent :**
  passé par `upgrade_model.py --role coder` le 07/12, il tombe à 45/56 contre 55/56, et recule
  dans 7 catégories sur 11 (`docs/modeles.md`). Un essai unique sur 14 questions ne suffit pas à
  choisir un modèle : c'est le golden complet, boucle de correction comprise, qui décide.
- **Le format SNCF reste l'obstacle commun** : apostrophes dans les en-têtes (`'Gare d'arrivée'`
  coupe la chaîne) et mois en texte. Aucun modèle n'en a vu à l'entraînement ; dans l'agent, ce
  sont les indices d'erreur et la boucle de correction qui les rattrapent (7/8 sur ce jeu au
  golden final du 02/12).

**Recommandation : ne pas adopter de modèle entraîné.** Avec 155 exemples sur trois jeux, le
fine-tuning ne bat pas le modèle de base de même taille, y compris le 14B de production. Il redeviendrait
intéressant avec des exemples tirés des formats réels d'un client (exports, en-têtes, codes
métier), là où un modèle généraliste bute de façon répétée. La chaîne est prête : collecte
vérifiée par les faits, entraînement, évaluation dans le sandbox.

**Ce qui manque pour adopter un modèle entraîné.** Fusionner l'adaptateur, le convertir en
GGUF pour Ollama, puis le faire passer par `upgrade_model.py --role coder` (le golden complet,
avec la boucle de correction).

```bash
uv run python scripts/finetune_collect.py --variantes 6          # collecte (~3 h 40)
uv run python scripts/finetune_data.py                           # export des exemples
uv run python scripts/finetune_data.py --evaluation              # questions réservées
uv venv .agent_data/qlora-venv --python 3.12
VIRTUAL_ENV=.agent_data/qlora-venv uv pip install torch==2.5.1 transformers==4.46.3 \
    peft==0.13.2 trl==0.12.2 bitsandbytes==0.45.0 accelerate==1.1.1 datasets==3.1.0
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py                    # 3B, entraînement
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --generation-seule # 3B, génération
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 7b          # 7B (~20 min)
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 7b --generation-seule
HF_HUB_DISABLE_XET=1 .agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 14b  # 14B (~30 min)
.agent_data/qlora-venv/bin/python scripts/finetune_qlora.py --base 14b --generation-seule
uv run python scripts/finetune_eval.py                           # sandbox, Ollama 14B compris, rapport
```
