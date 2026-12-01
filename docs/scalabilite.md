# Passage à l'échelle : jeux de plusieurs Go

Point (d) de la réunion du 23/10 : *étudier la scalabilité sur des jeux de plusieurs Go (CSV, SQL,
gros volumes), l'impact sur l'infrastructure et les coûts.*

## Ce qui grossit, ce qui ne grossit pas

| Partie de l'agent | Dépend de la taille des données ? |
|---|---|
| Appels au LLM (plan, code, critique, synthèse) | **Non.** Le LLM ne voit que le profil : une ligne par colonne, quelle que soit la longueur du fichier. Le coût en tokens et en GPU d'un run ne change pas avec le volume. |
| Profilage | Oui : il lit tout le fichier. |
| Exécution du code généré | Oui : c'est elle qui touche aux données, dans un sandbox limité à **2 Go de mémoire et 2 cœurs**. |

Le risque n'est donc pas le coût du LLM : c'est que le profilage devienne lent, et surtout que le
code généré **dépasse la mémoire du sandbox** et soit tué.

## Mesures

`scripts/bench_scale.py` fabrique des CSV de taille croissante en répétant Superstore, puis mesure
chaque opération dans un processus neuf (durée, mémoire maximale). Résultats bruts :
[`scalabilite-mesures.json`](scalabilite-mesures.json). Poste de 28 cœurs et 15 Go de RAM ; les
agrégations DuckDB sont limitées à 2 cœurs, comme dans le sandbox. Mesuré de 0,25 à **10 Go**
(45,7 M lignes) ; une mesure dont la mémoire estimée dépasse la RAM du poste n'est pas lancée.

| Opération | 0,25 Go | 1 Go | 2,5 Go | 5 Go | **10 Go** |
|---|---|---|---|---|---|
| Lignes | 1,2 M | 4,6 M | 11,5 M | 22,9 M | **45,7 M** |
| Profilage pandas (avant) | 20 s · 836 Mo | 79 s · 2 953 Mo | 244 s · 6 835 Mo | non lancé (~14 Go) | non lancé (~29 Go) |
| **Profilage DuckDB (maintenant)** | 4 s · 933 Mo | 6 s · 1 334 Mo | 11 s · 1 874 Mo | 20 s · 1 897 Mo | **34 s · 1 753 Mo** |
| Calcul type, pandas sur tout le fichier | 2,1 s · 827 Mo | 7,9 s · 2 927 Mo (dépasse) | 24 s · 6 813 Mo (dépasse) | non lancé (~14 Go) | non lancé (~29 Go) |
| Calcul type, pandas sur 2 colonnes (`usecols`) | 1,1 s · 261 Mo | 3,7 s · 687 Mo | 10 s · 1 508 Mo | 19 s · 2 885 Mo (dépasse) | 39 s · 5 343 Mo (dépasse) |
| **Calcul type, DuckDB (2 cœurs)** | 0,3 s · 207 Mo | 0,9 s · 249 Mo | 2,3 s · 257 Mo | 4,4 s · 256 Mo | **10,4 s · 254 Mo** |
| Même calcul sur Parquet (DuckDB) | 0,06 s · 69 Mo | 0,07 s · 71 Mo | 0,12 s · 70 Mo | 0,27 s · 72 Mo | 0,47 s · 84 Mo |

*Calcul type : chiffre d'affaires par année, l'opération la plus fréquente du golden dataset.
« Dépasse » : au-delà des 2 Go du sandbox, le code serait tué. Le profilage tourne hors sandbox.*

**Lecture.**
- **pandas** occupe environ **2,9 fois la taille du fichier** en mémoire : le code que l'agent
  écrivait au départ (`pd.read_csv` du fichier entier) dépasse le sandbox dès ~0,7 Go de CSV.
  Même en ne lisant que deux colonnes, il le dépasse vers 3,5 Go.
- **DuckDB** parcourt le fichier sans le charger : sa mémoire reste à **~250 Mo de 0,25 à 10 Go**,
  et sa durée croît d'environ 1 s par Go sur 2 cœurs (10,4 s à 10 Go). L'extrapolation faite à
  1 Go (« quelques centaines de Mo et ~10 s ») est confirmée.
- **Le profilage DuckDB** passe à 34 s pour 10 Go (une quarantaine estimée), sa mémoire plafonne
  vers 1,8 Go : elle tient à l'échantillon de 100 000 lignes, pas au volume. Il tourne hors
  sandbox, sur le poste.
- **Le Parquet** divise le stockage par ~9 (1,09 Go pour 10 Go de CSV) et le calcul par ~20.

## Ce qui a changé dans l'agent

1. **Profilage sans chargement.** Au-delà de 200 Mo (`LARGE_FILE_MB`), `profile_csv` passe par
   DuckDB : nombre de lignes, valeurs manquantes, bornes, moyennes, quantiles et période des dates
   sur **tout** le fichier, en une passe parallèle ; nature des colonnes et modalités sur un
   échantillon aléatoire de 100 000 lignes. Sur les trois jeux du projet, le profil obtenu est
   identique à celui de pandas (types, dates, valeurs manquantes, moyennes). Le nombre de valeurs
   distinctes et les quantiles sont approchés. Le profil indique comment il a été calculé
   (`profiling`) et la taille du fichier (`size_mb`).
2. **Consigne au générateur de code.** Pour un fichier volumineux, le prompt indique sa taille et
   interdit de le charger entier avec pandas : agrégation en SQL avec DuckDB, ou échantillon des
   seules colonnes utiles quand pandas est nécessaire (modèle, test). Le SQL d'exemple du prompt a
   été vérifié sur le vrai fichier Superstore.
3. **DuckDB 1.5.5 dans le sandbox** (au lieu de 1.1.3), la même version que l'agent : elle lit en
   mode tolérant (`strict_mode=false`) les CSV non conformes, comme Superstore et ses fins de ligne
   CR, que la lecture stricte refuse.

## Impact sur l'infrastructure et les coûts

- **Pas de machine plus grosse pour quelques Go.** Avec DuckDB, le sandbox de 2 Go suffit ; avec
  pandas, il faudrait ~3 Go de RAM par Go de données, par run.
- **Le coût d'un run ne bouge presque pas.** Il est dominé par le LLM (`docs/finops/`), qui ne
  dépend pas du volume. Le calcul sur les données ajoute de l'ordre d'une seconde par Go, à
  comparer aux ~50 à 80 s d'un run.
- **Le stockage devient le premier poste.** Un jeu de 10 Go en CSV occupe 10 Go sur le poste ;
  converti en Parquet, nettement moins (×9 sur nos données répétées, qui se compressent
  anormalement bien : à mesurer sur de vraies données) et il se lit plus vite.
- **Au-delà de quelques dizaines de Go**, la limite devient le disque et les entrées-sorties d'un
  seul poste. C'est le point où le calcul doit aller vers la plateforme de données plutôt que les
  données vers l'agent.

## Sources SQL et data platform

L'agent lit aujourd'hui des fichiers. Pour une base ou un entrepôt, deux patterns, du plus simple au
plus intégré :

1. **Extraction en Parquet** : la plateforme exporte la table ou la vue utile en Parquet, l'agent
   la lit comme un fichier. Aucun changement de l'agent ; adapté au POC et aux volumes moyens.
2. **Calcul poussé dans l'entrepôt** : le profil est calculé par des requêtes d'agrégation sur la
   table (même principe que `SUMMARIZE`), le LLM génère du SQL au lieu de Python, et l'entrepôt
   l'exécute. Les garde-fous du sandbox changent de forme : compte en lecture seule, délai maximal
   par requête, limite de lignes renvoyées. Le principe « le LLM ne voit que le profil » reste
   identique.

Le choix dépend des plateformes et abonnements existants chez Wavestone (point f de la réunion).

## Limites

- Les fichiers de test répètent Superstore : la compression Parquet est surestimée, et la
  distribution des valeurs n'est pas celle d'un vrai jeu de plusieurs Go.
- **Run complet de l'agent sur un CSV d'1 Go (15/11/2026)** : profil DuckDB des 4,6 M lignes, code
  généré qui agrège avec DuckDB sans charger le fichier, réussi à la 2e tentative (une erreur
  corrigée par la boucle), 49 s au total. Chiffres justes (2012 : 2 042 260 160, identique au
  benchmark). Mais la synthèse a ajouté une phrase sur « 2017 et 2018 », années absentes des
  données : un défaut de l'étage 2, sans lien avec le volume, à surveiller.
- **Run complet de l'agent sur un CSV de 10 Go (01/12/2026)**, question « Quel est le chiffre
  d'affaires de chaque année ? » sur 45,7 M lignes : réussi au premier essai, **119 s** au total
  (dont ~35 s de profilage), 1,9 Go de mémoire pour le processus de l'agent. Le code agrège avec
  DuckDB dans le sandbox de 2 Go (13,7 s d'exécution). Les quatre chiffres d'affaires sont
  identiques à la référence DuckDB (2009 : 22 889 300 359). Les premiers essais ont révélé trois
  défauts, sans lien avec le volume, corrigés depuis :
  - le code avait rédigé un constat sur « 2016, 2017 et 2018 » aux chiffres inventés, repris par
    la synthèse (le run d'1 Go avait déjà cité « 2017 et 2018 ») : un constat qui ne cite que
    des années absentes des tables est désormais écarté (`rendering/fidelity.py`) ;
  - `import duckdb` oublié : ajouté automatiquement, comme `pandas` et `numpy` ;
  - le profil d'un gros fichier changeait d'un profilage à l'autre (quantiles approchés calculés
    en parallèle), donc le prompt et le code aussi : un run a épuisé ses 5 essais sur une
    requête SQL qu'un autre écrivait juste du premier coup. Les quantiles sont retirés du profil
    des gros fichiers ; trois profils successifs sont maintenant identiques.
- Le cache a resservi la réponse défectueuse après la correction : `CACHE_VERSION` est
  incrémenté quand une correction change les réponses (`docs/cache.md`).
