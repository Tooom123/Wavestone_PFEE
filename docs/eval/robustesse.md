# Golden dataset : robustesse aux reformulations

> Généré par `scripts/golden_robustesse.py` le 2026-12-01. Ne pas modifier à la main.

Chaque question réalisable de `telco_churn`, `superstore` et `bank_marketing` a été reformulée par le planificateur (même sens, mêmes chiffres), puis posée à l'agent et notée avec les faits attendus de la question d'origine. `personality`, `tgv_regularite` et les jeux dérivés n'en ont pas : ils sont réservés à l'évaluation du fine-tuning.

| Passage | Reformulations réussies |
|---|---|
| Collecte (agent de la nuit du 01/12) | **129/173 (75 %)** |

## Par catégorie (Collecte (agent de la nuit du 01/12))

| Catégorie | Réussies |
|---|---|
| agregat | 27/31 (87 %) |
| comparaison | 13/24 (54 %) |
| temporel | 15/17 (88 %) |
| relation | 16/24 (67 %) |
| classement | 19/24 (79 %) |
| filtre | 17/17 (100 %) |
| qualite | 18/24 (75 %) |
| ambiguite | 4/12 (33 %) |

## Par jeu (Collecte (agent de la nuit du 01/12))

| Jeu | Réussies |
|---|---|
| telco_churn | 45/58 (78 %) |
| superstore | 54/68 (79 %) |
| bank_marketing | 30/47 (64 %) |

## Par question (Collecte (agent de la nuit du 01/12))

Sensible : la question d'origine réussit, mais moins de 70 % de ses reformulations.

| Question | Originale | Reformulations | Faits le plus souvent manquants |
|---|---|---|---|
| `amb_bank_mois` | ✅ | 1/6 (17 %) · **sensible** | meilleur mois (taux) (5), son taux de souscription (2) |
| `cmp_seniors` | ✅ | 2/6 (33 %) · **sensible** | sens de la conclusion (2), taux de résiliation des seniors (2) |
| `cmp_segment` | ✅ | 3/6 (50 %) · **sensible** | son chiffre d'affaires (3) |
| `rel_anciennete` | ✅ | 3/6 (50 %) · **sensible** | ancienneté moyenne des partants (mois) (2), ancienneté moyenne des fidèles (mois) (2) |
| `cls_sous_categories` | ✅ | 3/6 (50 %) · **sensible** | n°1 des sous-catégories (3), n°2 des sous-catégories (3) |
| `agr_bank_taux` | ✅ | 3/6 (50 %) · **sensible** | taux de souscription (3) |
| `cmp_bank_contact` | ❌ | 3/6 (50 %) | taux de souscription sur fixe (3), taux de souscription sur portable (2) |
| `qlt_bank_doublons` | ✅ | 3/6 (50 %) · **sensible** | lignes en double (3) |
| `qlt_telco_total` | ✅ | 3/6 (50 %) · **sensible** | montants totaux manquants (3) |
| `amb_ss_region` | ✅ | 3/6 (50 %) · **sensible** | ses ventes (2), son profit (1) |
| `rel_remise_profit` | ✅ | 4/6 (67 %) · **sensible** | corrélation remise / profit (2) |
| `rel_bank_duree` | ✅ | 4/6 (67 %) · **sensible** | durée moyenne des appels avec souscription (s) (1), durée moyenne des appels sans souscription (s) (1) |
| `tmp_profit` | ✅ | 4/5 (80 %) | profit 2011 (1), profit 2012 (1) |
| `cmp_contrat` | ✅ | 5/6 (83 %) | taux de résiliation (Month-to-month) (1), taux de résiliation (One year) (1) |
| `tmp_commandes` | ✅ | 5/6 (83 %) | nombre de commandes cette année-là (1) |
| `rel_facture` | ✅ | 5/6 (83 %) | facture moyenne des partants (1), facture moyenne des fidèles (1) |
| `cls_region` | ✅ | 5/6 (83 %) | ses ventes (1) |
| `cls_bank_metier` | ✅ | 5/6 (83 %) | profession la plus souscriptrice (1), son taux de souscription (1) |
| `agr_churn` | ✅ | 8/9 (89 %) | taux de résiliation (1) |
| `agr_ca_profit` | ✅ | 9/9 (100 %) | — |
| `agr_facture` | ✅ | 7/7 (100 %) | — |
| `tmp_ca_annuel` | ✅ | 6/6 (100 %) | — |
| `cls_paiement` | ✅ | 6/6 (100 %) | — |
| `flt_bank_seniors` | ✅ | 5/5 (100 %) | — |
| `flt_ss_west` | ✅ | 6/6 (100 %) | — |
| `flt_telco_mensuel` | ✅ | 6/6 (100 %) | — |
| `qlt_bank_defaut` | ✅ | 6/6 (100 %) | — |
| `qlt_ss_marge` | ✅ | 6/6 (100 %) | — |
