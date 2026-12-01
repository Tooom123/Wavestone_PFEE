# Fine-tuning : premier entraînement QLoRA

> Généré par `scripts/finetune_eval.py` le 2026-12-01. Démarche : [`fine-tuning.md`](fine-tuning.md).

## Entraînement

| | |
|---|---|
| Modèle de base | `unsloth/Qwen2.5-Coder-3B-Instruct-bnb-4bit` (4 bits) |
| Exemples (code validé, jeux d'entraînement) | 155 |
| Époques | 3 |
| Longueur des exemples (tokens) | 1496 en moyenne, 2036 au plus |
| Durée | 10.0 min (RTX 4070 SUPER) |
| Mémoire GPU au pic | 6.87 Go |
| Perte (début → fin) | 0.228 → 0.065 |

## Évaluation sur des jeux jamais vus à l'entraînement

14 questions du golden dataset sur `personality` et `tgv_regularite`. Même plan, même prompt, un seul essai par modèle (sans boucle de correction). Le code est exécuté dans le sandbox ; on compte les faits attendus présents dans ses résultats.

| Modèle | Code exécuté sans erreur | Tous les faits trouvés | Part moyenne des faits |
|---|---|---|---|
| 3B de base | 5/14 | 5/14 | 36% |
| 3B + adaptateur QLoRA | 7/14 | 7/14 | 50% |

| Question | Base | Adapté |
|---|---|---|
| `agr_revenu` | 100% | 100% |
| `cmp_enfants` | 100% | 100% |
| `tmp_recrutement` | 100% (erreur) | 100% |
| `rel_revenu_vin` | 0% | 100% |
| `cls_depense` | 0% (erreur) | 100% |
| `agr_tgv_annulation` | 0% (erreur) | 0% (erreur) |
| `cmp_tgv_service` | 0% (erreur) | 0% (erreur) |
| `tmp_tgv_annulations` | 0% (erreur) | 0% (erreur) |
| `rel_tgv_duree` | 0% (erreur) | 0% (erreur) |
| `cls_tgv_gare` | 0% (erreur) | 0% (erreur) |
| `flt_pers_phd` | 100% | 100% |
| `flt_tgv_montparnasse` | 0% (erreur) | 0% (erreur) |
| `qlt_pers_revenu` | 100% | 100% |
| `amb_tgv_fiabilite` | 0% (erreur) | 0% (erreur) |
