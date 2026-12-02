# Golden dataset : robustesse aux reformulations

> Généré par `scripts/golden_robustesse.py` le 2026-12-02. Ne pas modifier à la main.

Chaque question réalisable de `telco_churn`, `superstore` et `bank_marketing` a été reformulée par le planificateur (même sens, mêmes chiffres), puis posée à l'agent et notée avec les faits attendus de la question d'origine. `personality`, `tgv_regularite` et les jeux dérivés n'en ont pas : ils sont réservés à l'évaluation du fine-tuning.

| Passage | Reformulations réussies |
|---|---|
| Collecte (agent de la nuit du 01/12) | **129/173 (75 %)** |
| Rejeu avec le code actuel | **129/173 (75 %)** |

## Par catégorie (Rejeu avec le code actuel)

| Catégorie | Réussies |
|---|---|
| agregat | 28/31 (90 %) |
| comparaison | 17/24 (71 %) |
| temporel | 13/17 (76 %) |
| relation | 13/24 (54 %) |
| classement | 20/24 (83 %) |
| filtre | 17/17 (100 %) |
| qualite | 17/24 (71 %) |
| ambiguite | 4/12 (33 %) |

## Par jeu (Rejeu avec le code actuel)

| Jeu | Réussies |
|---|---|
| telco_churn | 46/58 (79 %) |
| superstore | 51/68 (75 %) |
| bank_marketing | 32/47 (68 %) |

## Par question (Rejeu avec le code actuel)

Sensible : la question d'origine réussit, mais moins de 70 % de ses reformulations.

| Question | Originale | Reformulations | Faits le plus souvent manquants |
|---|---|---|---|
| `amb_bank_mois` | ✅ | 0/6 (0 %) · **sensible** | meilleur mois (taux) (5), son taux de souscription (4) |
| `cmp_seniors` | ✅ | 2/6 (33 %) · **sensible** | sens de la conclusion (3), taux de résiliation des seniors (1) |
| `rel_anciennete` | ✅ | 2/6 (33 %) · **sensible** | ancienneté moyenne des partants (mois) (4), ancienneté moyenne des fidèles (mois) (4) |
| `cmp_segment` | ✅ | 3/6 (50 %) · **sensible** | son chiffre d'affaires (3) |
| `rel_remise_profit` | ✅ | 3/6 (50 %) · **sensible** | corrélation remise / profit (3) |
| `cls_sous_categories` | ✅ | 3/6 (50 %) · **sensible** | n°1 des sous-catégories (3), n°2 des sous-catégories (3) |
| `agr_bank_taux` | ✅ | 3/6 (50 %) · **sensible** | taux de souscription (3) |
| `rel_bank_duree` | ✅ | 3/6 (50 %) · **sensible** | durée moyenne des appels avec souscription (s) (3), durée moyenne des appels sans souscription (s) (3) |
| `qlt_telco_total` | ✅ | 3/6 (50 %) · **sensible** | montants totaux manquants (3) |
| `tmp_profit` | ✅ | 3/5 (60 %) · **sensible** | profit 2011 (2), profit 2012 (2) |
| `tmp_commandes` | ✅ | 4/6 (67 %) · **sensible** | nombre de commandes cette année-là (2) |
| `qlt_bank_doublons` | ✅ | 4/6 (67 %) · **sensible** | lignes en double (2) |
| `amb_ss_region` | ✅ | 4/6 (67 %) · **sensible** | son profit (2) |
| `rel_facture` | ✅ | 5/6 (83 %) | facture moyenne des partants (1), facture moyenne des fidèles (1) |
| `cls_region` | ✅ | 5/6 (83 %) | ses ventes (1) |
| `qlt_bank_defaut` | ✅ | 5/6 (83 %) | clients au statut de défaut inconnu (1) |
| `qlt_ss_marge` | ✅ | 5/6 (83 %) | marges manquantes (1) |
| `agr_churn` | ✅ | 9/9 (100 %) | — |
| `agr_ca_profit` | ✅ | 9/9 (100 %) | — |
| `agr_facture` | ✅ | 7/7 (100 %) | — |
| `cmp_contrat` | ✅ | 6/6 (100 %) | — |
| `tmp_ca_annuel` | ✅ | 6/6 (100 %) | — |
| `cls_paiement` | ✅ | 6/6 (100 %) | — |
| `cmp_bank_contact` | ✅ | 6/6 (100 %) | — |
| `cls_bank_metier` | ✅ | 6/6 (100 %) | — |
| `flt_bank_seniors` | ✅ | 5/5 (100 %) | — |
| `flt_ss_west` | ✅ | 6/6 (100 %) | — |
| `flt_telco_mensuel` | ✅ | 6/6 (100 %) | — |
