# Fine-tuning : entraînements QLoRA

> Généré par `scripts/finetune_eval.py` le 2026-12-07. Démarche : [`fine-tuning.md`](fine-tuning.md).

## Entraînements

| | 3B | 7B | 14B |
|---|---|---|---|
| Modèle de base | `unsloth/Qwen2.5-Coder-3B-Instruct-bnb-4bit` (4 bits) | `unsloth/Qwen2.5-Coder-7B-Instruct-bnb-4bit` (4 bits) | `unsloth/Qwen2.5-Coder-14B-Instruct-bnb-4bit` (4 bits) |
| Exemples (code validé, jeux d'entraînement) | 155 | 155 | 155 |
| Époques | 3 | 3 | 3 |
| Longueur des exemples (tokens) | 1496 en moyenne, 2036 au plus | 1496 en moyenne, 2036 au plus | 1496 en moyenne, 2036 au plus |
| Durée (RTX 4070 SUPER) | 10.0 min | 19.8 min | 29.0 min |
| Mémoire GPU au pic | 6.87 Go | 10.84 Go | 10.73 Go |
| Perte (début → fin) | 0.228 → 0.065 | 0.178 → 0.049 | 0.093 → 0.028 |

## Évaluation sur des jeux jamais vus à l'entraînement

14 questions du golden dataset sur `personality` et `tgv_regularite`. Même plan, même prompt, un seul essai par modèle (sans boucle de correction ni indice d'erreur). Le code reçoit les mêmes corrections automatiques que dans l'agent (imports oubliés, décimales des taux), puis il est exécuté dans le sandbox ; on compte les faits attendus présents dans ses résultats.

| Modèle | Code exécuté sans erreur | Tous les faits trouvés | Part moyenne des faits |
|---|---|---|---|
| 3B de base | 5/14 | 5/14 | 36% |
| 3B + QLoRA | 7/14 | 7/14 | 50% |
| 7B de base | 10/14 | 10/14 | 71% |
| 7B + QLoRA | 8/14 | 9/14 | 64% |
| 14B de base | 11/14 | 11/14 | 79% |
| 14B + QLoRA | 11/14 | 11/14 | 79% |
| qwen2.5-coder:14b (production) | 10/14 | 10/14 | 71% |

| Question | 3B de base | 3B + QLoRA | 7B de base | 7B + QLoRA | 14B de base | 14B + QLoRA | qwen2.5-coder:14b (production) |
|---|---|---|---|---|---|---|---|
| `agr_revenu` | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| `cmp_enfants` | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| `tmp_recrutement` | 100% (erreur) | 100% | 100% | 100% | 100% | 100% | 100% |
| `rel_revenu_vin` | 0% | 100% | 100% | 100% | 100% | 100% | 100% |
| `cls_depense` | 0% (erreur) | 100% | 100% | 100% | 100% | 100% | 0% (erreur) |
| `agr_tgv_annulation` | 0% (erreur) | 0% (erreur) | 100% | 0% (erreur) | 100% | 100% | 100% |
| `cmp_tgv_service` | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) |
| `tmp_tgv_annulations` | 0% (erreur) | 0% (erreur) | 100% | 100% (erreur) | 100% | 100% (erreur) | 100% (erreur) |
| `rel_tgv_duree` | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% | 0% (erreur) |
| `cls_tgv_gare` | 0% (erreur) | 0% (erreur) | 100% | 100% | 100% | 100% | 100% |
| `flt_pers_phd` | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| `flt_tgv_montparnasse` | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% |
| `qlt_pers_revenu` | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| `amb_tgv_fiabilite` | 0% (erreur) | 0% (erreur) | 0% (erreur) | 0% (erreur) | 100% | 100% | 100% |
