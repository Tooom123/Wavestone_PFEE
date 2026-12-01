# Cache : mesures

> Généré par `scripts/cache_bench.py` le 2026-12-01 (planner = gemma4:e4b, coder = qwen2.5-coder:14b, critic = qwen2.5-coder:14b, synthesis = gemma4:e4b). Une mesure par cas : les durées varient d'un run à l'autre. Démarche : `docs/cache.md`.

## 1. Réponses servies par le cache

| Question posée | Servie par le cache ? | Durée | Réponse juste |
|---|---|---|---|
| `cmp_contrat` (premier passage) | non (run complet) | 61 s | ✅ |
| `cmp_contrat`, même question, casse et ponctuation changées : « LE TAUX DE RÉSILIATION VARIE-T-IL SELON LE TYPE DE CONTRAT. » | exacte | 0.0 s | ✅ |
| `cmp_contrat`, reformulation : « Selon le type de contrat, le taux de résiliation est-il différent ? » | similaire | 5.2 s | ✅ |
| Proche de `cmp_contrat`, autre calcul : « Le taux de résiliation varie-t-il selon le moyen de paiement ? Lequel est le plus élevé ? » | non (run complet) | 63 s | ✅ |
| `tmp_ca_annuel` (premier passage) | non (run complet) ; pas mis en cache : chiffre à vérifier ou essais épuisés | 126 s | ✅ |
| `tmp_ca_annuel`, même question, casse et ponctuation changées : « COMMENT LE CHIFFRE D'AFFAIRES A-T-IL ÉVOLUÉ D'UNE ANNÉE À L'AUTRE DE 2009 À 2012. » | non (run complet) ; pas mis en cache : chiffre à vérifier ou essais épuisés | 75.6 s | ✅ |
| `tmp_ca_annuel`, reformulation : « De 2009 à 2012, comment le chiffre d'affaires a-t-il évolué d'une année sur l'autre ? » | non (run complet) | 79.1 s | ✅ |
| Proche de `tmp_ca_annuel`, autre calcul : « Comment le profit a-t-il évolué d'une année à l'autre de 2011 à 2012 ? » | non (run complet) | 66 s | ✅ |
| `cls_region` (premier passage) | non (run complet) | 50 s | ✅ |
| `cls_region`, même question, casse et ponctuation changées : « QUELLE RÉGION RÉALISE LE PLUS DE VENTES. » | exacte | 0.0 s | ✅ |
| `cls_region`, reformulation : « Quelle est la région qui réalise le plus de ventes ? » | similaire | 4.5 s | ✅ |
| Proche de `cls_region`, autre calcul : « Quel segment de clientèle réalise le plus de ventes ? » | non (run complet) | 56 s | ✅ |

## 2. Réutilisation du code d'une question proche

La cible est traitée sans cache, puis avec le code validé de la source en exemple.

| Cible (faits de) ; source du code | Sans réutilisation | Avec réutilisation |
|---|---|---|
| « Le taux de résiliation varie-t-il selon le moyen de paiement ? Lequel est le plus élevé ? » (`cls_paiement`) ; `cmp_contrat` | 74 s, 1 essai(s), ✅ | 63 s, 1 essai(s), ✅ |
| « Comment le profit a-t-il évolué d'une année à l'autre de 2011 à 2012 ? » (`tmp_profit`) ; `tmp_ca_annuel` | 60 s, 1 essai(s), ✅ | 66 s, 1 essai(s), ✅ |
| « Quel segment de clientèle réalise le plus de ventes ? » (`cmp_segment`) ; `cls_region` | 52 s, 1 essai(s), ✅ | 56 s, 1 essai(s), ✅ |
