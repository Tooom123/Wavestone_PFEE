# Golden dataset : stabilité sur deux passages

> Généré par `scripts/golden_stability.py` le 2026-12-01 (planner = gemma4:e4b, coder = qwen2.5-coder:14b, critic = qwen2.5-coder:14b, synthesis = gemma4:e4b). Ne pas modifier à la main.

| | Questions |
|---|---|
| Réussies au passage 1 | 51/56 |
| Réussies au passage 2 | 51/56 |
| Réussies aux deux passages (score prudent) | **51/56** |
| Échouées aux deux passages | 5/56 |
| Fragiles (verdict différent d'un passage à l'autre) | 0/56 |

## Par catégorie (réussies aux deux passages)

| Catégorie | Stables et réussies | Fragiles | Échouées deux fois |
|---|---|---|---|
| agregat | 6/6 | 0 | 0 |
| comparaison | 4/6 | 0 | 2 |
| temporel | 4/5 | 0 | 1 |
| relation | 5/6 | 0 | 1 |
| classement | 6/6 | 0 | 0 |
| hors_perimetre | 6/6 | 0 | 0 |
| filtre | 5/5 | 0 | 0 |
| qualite | 5/5 | 0 | 0 |
| ambiguite | 2/3 | 0 | 1 |
| jointure | 4/4 | 0 | 0 |
| securite | 4/4 | 0 | 0 |

## Échecs constants

| Question | Passage 1 | Passage 2 | Faits manquants |
|---|---|---|---|
| `cmp_bank_contact` | ❌ | ❌ | taux de souscription sur fixe |
| `cmp_tgv_service` | ❌ | ❌ | retard moyen à l'arrivée, international (min), retard moyen à l'arrivée, national (min) |
| `tmp_tgv_annulations` | ❌ | ❌ | taux d'annulation 2019, taux d'annulation 2020, taux d'annulation 2021, taux d'annulation 2022, taux d'annulation 2023 |
| `rel_tgv_duree` | ❌ | ❌ | corrélation durée / retard |
| `amb_tgv_fiabilite` | ❌ | ❌ | arrivée (annulations) |
