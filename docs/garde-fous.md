# Garde-fous et leur suivi

Point (g) de la réunion du 23/10 : *monitorer les garde-fous, le nombre de blocages par agent et
le flux qui y mène.* Le golden dataset (`docs/eval/`) a montré pourquoi c'est prioritaire :
l'agent ne disait jamais qu'une question dépassait les données (0/4), et concluait parfois à
l'inverse de ses propres chiffres.

## Les garde-fous

| Agent | Garde-fou | Ce qu'il fait |
|---|---|---|
| Planificateur | `hors_perimetre` | Avant tout calcul, le planificateur vérifie que les données couvrent la question (une colonne, une période). Sinon : arrêt, réponse fixe qui dit ce qui manque, sans LLM ni chiffre. |
| Planificateur | — | Quand le profil contient deux variantes d'une même mesure (« Retard moyen de tous les trains à l'arrivée » et « … des trains en retard à l'arrivée »), une note signale la paire et demande la mesure générale, sauf restriction explicite de la question. Ajoutée aux seuls jeux concernés (le jeu SNCF parmi les sept) : le planificateur prenait la mesure restreinte pour « le retard moyen ». |
| Planificateur | `colonnes_inventees` | Les colonnes absentes du profil sont retirées du plan avant de générer du code. |
| Planificateur | — | Une question de qualité des données (doublons, manquants, inconnus) refusée est reposée une fois, avec une consigne réservée à ce cas : le profil ne montre pas les doublons, le code les calcule. Un champ `null` dans la réponse du modèle ne fait plus échouer le run. |
| Générateur de code | `code_en_erreur` | Le code qui échoue repart vers le générateur avec l'erreur, expurgée des valeurs de données. Pour une erreur connue, un indice déterministe dit en clair ce que l'expurgation masque : une colonne texte (Yes/No) dans un calcul numérique faisait échouer `cmp_seniors` cinq fois de suite ; avec l'indice, il passe au 2e essai (3 runs sur 3). Second indice, « sélection vide » : `tmp_ca_annuel` retire 2009 par un `dropna` puis l'y cherche ; l'indice ne le corrige qu'une fois sur trois, le générateur alterne `.item()` et `.values[0]` sans toucher au `dropna`. |
| Générateur de code | — | Les imports oubliés (`pd.`, `np.` sans `import`) sont ajoutés avant exécution : observé sur chaque CSV à `;`, l'oubli coûtait un essai complet. Indices supplémentaires pour les en-têtes français : apostrophe dans un nom de colonne (`'Gare d'arrivée'` coupe la chaîne), mois en texte (`2018-01`) traité comme une date. |
| Générateur de code | — | Un taux affiché avec 0 à 2 décimales dans le code (`f"{taux:.2f}"`, 0,05 pour 5,23 %) passe à 4 décimales : la synthèse ne voit que ce texte. Seuls les noms de variables de taux sont concernés, le calcul n'est pas touché. |
| Sandbox | `delai_depasse` | Le code est tué au-delà de `SANDBOX_TIMEOUT_SECONDS`. |
| Critique | `resultat_rejete` | Un constat qui contient `nan` (moyenne d'une sélection vide) est rejeté sans appeler le LLM, avec l'indice de reprendre les valeurs exactes du profil : `cmp_tgv_service` filtrait `'TGV International'` au lieu de `'International'`, et la critique LLM acceptait « nan minutes ». |
| Critique | `resultat_rejete`, `replanification` | Le résultat est rejeté s'il ne répond pas au plan ; la critique peut demander un nouveau plan. |
| Boucle | `plafond_iterations` | Au bout de `MAX_ITERATIONS` essais, le meilleur résultat obtenu est rendu. |
| Humain | `plan_refuse` | Le plan peut être refusé avant toute exécution. |
| Synthèse | `constat_contredit` | Un constat rédigé par le code qui cite, pour des groupes présents dans une table, des chiffres absents de cette table est écarté avant la synthèse : les tables calculées font foi. |
| Synthèse | `chiffre_non_etaye`, `chiffre_signale` | La réponse est relue avec les règles de la métrique de fidélité du golden dataset. Un chiffre ou une année absents des résultats entraîne une réécriture ; s'il persiste, il est signalé dans la réponse « à vérifier ». |
| Synthèse | `conclusion_contredite`, `conclusion_signalee` | Question fermée (oui/non) : le critique (`qwen2.5-coder:14b`) répond à la question d'après les seuls chiffres, et le sens de la première phrase est lu par des règles fixes (`polarity.py`). S'ils divergent, réécriture qui commence par le bon « Oui » ou « Non » ; si le désaccord persiste, la réponse le signale. |
| Synthèse | `reponse_sans_chiffre` | Une réponse qui ne cite aucun chiffre alors que les résultats en contiennent est réécrite une fois (observé : une lettre « Monsieur/Madame le Décideur » sans un seul taux). |
| Synthèse | `libelle_abrege` | Un nom en plusieurs mots cité par un constat (« PARIS LYON ») et abrégé dans la réponse (« Paris ») entraîne une réécriture qui recopie le nom entier. |
| Synthèse | — | Les cellules de texte longues (récits d'incidents du jeu SNCF, plusieurs centaines de caractères) sont coupées à 80 caractères avant la synthèse : elles noyaient la question. |
| Client LLM | — | Ollama coupe sans erreur un prompt qui dépasse son contexte par défaut (4 096 tokens) : une synthèse TGV de 31 000 caractères arrivait au modèle sans la question. Un prompt long demande désormais un contexte adapté (jusqu'à `LLM_MAX_CONTEXT`, 16 384) ; un prompt court garde la requête inchangée. Un prompt coupé malgré tout est journalisé. |
| Profilage | — | Le séparateur des CSV est détecté (`;` des exports français) et donné au générateur de code. Sans cela, un export européen était lu comme une seule colonne. Une colonne texte aux valeurs très répétées (60 gares sur 13 000 lignes) est traitée comme une catégorie : ses modalités apparaissent dans le profil, et le générateur filtre sur « PARIS MONTPARNASSE » tel qu'il est écrit. |

**Pourquoi le contrôle du sens de la conclusion.** La synthèse (`gemma4:e4b`) ouvrait parfois
par un « Non » à contresens : « Non, les seniors ne résilient pas davantage », chiffres justes à
l'appui (41,68 % contre 23,65 %). Sur 18 synthèses rejouées des six questions fermées : 15
justes sans contrôle, **18 avec**. Demander au second modèle si la phrase « va dans le sens des
chiffres » ne suffisait pas (il laissait passer la double négation de `cmp_enfants`) ; lui faire
répondre à la question d'après les chiffres, puis comparer à une lecture déterministe de la
phrase, si. Coût : un appel du critique par question fermée, et un échange des deux modèles en
mémoire GPU (environ 15 à 30 s sur 12 Go).

S'y ajoutent trois consignes de rédaction, issues des erreurs observées :
- le planificateur prévoit, pour toute comparaison de groupes, une étape qui calcule l'indicateur
  de chaque groupe (taux, moyenne), pas seulement un test ou un coefficient ;
- la synthèse cite la valeur de chaque groupe avant de conclure, et sa conclusion va dans le
  sens de ces valeurs ;
- la synthèse recopie les chiffres sans les arrondir au-delà d'une décimale (« 42 % » pour
  41,68 %, ou « 1 100 » pour 1 106, faisaient échouer des réponses justes).

**Pourquoi un contrôle de fidélité déterministe.** Sur `cmp_contrat`, le code a produit une
table juste (42,7 % de résiliation pour les contrats mensuels) et, à côté, un constat faux
(26,54 %, le taux global) : la synthèse a repris le constat. Sur le run d'1 Go, elle a cité
« 2017 et 2018 » pour des données 2009-2012. Ni la critique ni la consigne de citer chaque groupe
ne l'ont empêché ; une relecture des chiffres, sans LLM, si (`rendering/fidelity.py`). Les écarts
et rapports entre chiffres d'une table (« 39,9 points d'écart ») sont acceptés.

**Pourquoi la faisabilité est jugée par le planificateur.** Une règle fixe ne suffit pas :
« combien de clients à Paris ? » cite des mots qui ne sont pas des colonnes, mais « quel est le
revenu moyen ? » aussi. Le planificateur voit le profil, et désormais la **période couverte** par
chaque colonne de dates (`date_range` du profil), ce qui lui permet de refuser une question sur
2015 quand les commandes s'arrêtent en 2012. Quand il refuse, le texte de la réponse est écrit
par le code et non par le modèle : il ne peut pas proposer d'indicateur de substitution.

**Mesure** (`scripts/run_golden.py --faisabilite`, résultat dans
[`eval/faisabilite.md`](eval/faisabilite.md)) : 24 décisions justes sur 24. Les 4 questions hors
périmètre sont refusées avec la bonne raison, aucune des 20 questions réalisables ne l'est. Les 4
réponses d'abstention passent le golden dataset (elles étaient toutes en échec).

## Le suivi

Chaque déclenchement est noté dans l'ordre (`RunTrace.block`) et sort par trois voies :

1. **En direct**, un événement `guardrail` dans le flux du run (le front le reçoit).
2. **À la fin du run**, dans `metrics.guardrails` (la liste ordonnée) et
   `metrics.guardrail_counts` (par agent). Le rapport du front affiche « Garde-fous déclenchés ».
3. **Dans le temps**, une ligne par run dans un journal JSONL (`GUARDRAIL_LOG`, par défaut
   `.agent_data/garde-fous.jsonl`, non versionné). Le journal ne contient ni question ni donnée :
   jeux de données, issue du run, durée, garde-fous.

```bash
uv run agent-data garde-fous
```

```
12 run(s)

Issues :
     8  réponse produite
     3  question hors périmètre, aucun calcul
     1  plafond d'itérations atteint

Declenchements par agent :
     6  coder
     4  critic
     3  planner
     1  boucle

Enchainements les plus frequents (runs sans reponse acceptee) :
     3  planner:hors_perimetre
     1  coder:code_en_erreur x3 > critic:resultat_rejete > boucle:plafond_iterations
```

*(Sortie d'exemple : la forme, pas une mesure.)*

## Vers une data platform

Le journal est volontairement un fichier plat : en production, la même ligne part vers l'outil de
supervision de la plateforme (Langfuse est déjà configurable dans `config.py`, ou une table de
logs). Les indicateurs à suivre : part des runs hors périmètre (questions que les utilisateurs
posent et que les données ne couvrent pas, utile pour savoir quelles données ajouter), part des
runs au plafond, et l'agent qui bloque le plus.
