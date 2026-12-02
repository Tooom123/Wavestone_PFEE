# Golden dataset : stabilité sur deux passages

> Généré par `scripts/golden_stability.py` le 2026-12-02 (planner = gemma4:e4b, coder = qwen2.5-coder:14b, critic = qwen2.5-coder:14b, synthesis = gemma4:e4b). Ne pas modifier à la main.

| | Questions |
|---|---|
| Réussies au passage 1 | 55/56 |
| Réussies au passage 2 | 55/56 |
| Réussies aux deux passages (score prudent) | **55/56** |
| Échouées aux deux passages | 1/56 |
| Fragiles (verdict différent d'un passage à l'autre) | 0/56 |

## Par catégorie (réussies aux deux passages)

| Catégorie | Stables et réussies | Fragiles | Échouées deux fois |
|---|---|---|---|
| agregat | 6/6 | 0 | 0 |
| comparaison | 6/6 | 0 | 0 |
| temporel | 5/5 | 0 | 0 |
| relation | 6/6 | 0 | 0 |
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
| `amb_tgv_fiabilite` | ❌ | ❌ | départ (annulations) |
