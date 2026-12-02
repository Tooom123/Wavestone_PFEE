# Cache en tête de pipeline

Demande de la réunion du 17/11 : *ajouter une couche de caching intelligent en début de pipeline
pour éviter les questions redondantes, et étudier la réutilisation de bouts de code similaires
pour gagner en coût et en temps.*

Un run complet coûte 50 à 90 s de GPU et environ 10 000 tokens (`docs/finops/`). Un décideur
repose souvent la même question, ou presque. Le cache (`src/agent_data/cache.py`) agit à deux
niveaux, du plus sûr au plus large.

## 1. Réutiliser la réponse

| Cas | Ce qui se passe | Coût |
|---|---|---|
| Même question (à la casse, aux accents et à la ponctuation près), même fichier, mêmes modèles | Le rapport déjà produit est renvoyé tel quel | Aucun appel au LLM, quelques millisecondes |
| Question proche : au moins la moitié des mots porteurs de sens en commun | Le planificateur confirme en un mot (OUI/NON) que les deux questions demandent le même calcul ; si oui, le rapport est renvoyé | Un appel court au lieu d'un run |
| Un mot de sens opposé (« plus » / « moins », « hausse » / « baisse »), un autre indicateur (« taux » / « nombre »), une négation ou un chiffre différent (« 2011 » / « 2012 ») | Jamais servi depuis le cache, sans même consulter le LLM | — |

La question en cache, sa date et le type de correspondance sont affichés au-dessus du rapport
(« Réponse servie par le cache »).

**Ce qui est mis en cache.** Seulement une analyse réussie et fidèle : plan réalisable, résultat
accepté par la critique, aucun chiffre signalé « à vérifier » par le contrôle de fidélité
(`docs/garde-fous.md`). Un refus hors périmètre n'est pas mis en cache : il ne coûte déjà qu'un
appel au planificateur.

**Invalidation.** La clé comprend :
- l'empreinte des fichiers : taille, date de modification, premier et dernier Mo du contenu.
  Un fichier remplacé ou complété ne sert plus d'anciennes réponses. Hacher tout un fichier de
  plusieurs Go coûterait plus que le cache ne fait gagner ;
- le nom du modèle de chaque rôle : une montée de version (`docs/modeles.md`) repart de zéro ;
- `CACHE_VERSION`, à incrémenter quand un prompt ou le contrat d'artefacts change.

## 2. Réutiliser le code

Sans réponse en cache, le code validé de l'analyse la plus proche sur les **mêmes fichiers**
(comparaison de la question et de sa reformulation par le planificateur) est donné en exemple
au générateur de code, au premier essai : il reprend la lecture du fichier, le nettoyage et les
calculs communs, et adapte le reste. La critique et le sandbox s'appliquent comme d'habitude :
le code réutilisé n'est jamais exécuté sans être revérifié. Le front signale la question dont
le code a servi de point de départ.

## Réglages et commandes

```bash
CACHE_PATH=.agent_data/cache.sqlite   # .env ; vide pour désactiver
uv run agent-data cache               # nombre de réponses en cache et de réponses servies
uv run agent-data cache vider
```

Le cache est un fichier SQLite local, comme les données : il ne sort pas du poste. Il contient
les résultats agrégés et le code, pas les lignes des fichiers. Les évaluations
(`scripts/run_golden.py`, `scripts/run_eval.py`) le désactivent : elles mesurent l'agent, pas le
cache.

## Gains

Une réponse servie par le cache évite un run complet : environ 80 s de GPU et environ 0,29 € au
coût complet du poste local, soit environ 0,10 € via une API cloud (`docs/finops/`). Le gain
réel dépend du taux de questions répétées, à mesurer sur un usage réel.

Mesures sur des paires de questions proches du golden dataset (réponse exacte, reformulation,
question piège, réutilisation de code) : [`cache-mesures.md`](cache-mesures.md), produites par
`scripts/cache_bench.py`. Ce qu'elles montrent (01/12/2026, une mesure par cas) :

- **Réponse servie** : la même question revient en moins de 0,1 s, une reformulation en 5 s
  (le temps de la confirmation par le LLM), au lieu de 50 à 125 s. Les réponses servies sont
  justes.
- **Aucune réponse servie à tort** : les trois questions proches mais différentes (autre groupe,
  autre indicateur, autres années) sont recalculées. « Quel segment réalise le plus de ventes ? »
  partage la moitié de ses mots avec « Quelle région… » : c'est la confirmation du LLM qui l'a
  écartée.
- **Une réponse douteuse n'est pas mise en cache** : la première réponse sur le chiffre
  d'affaires annuel avait un chiffre signalé « à vérifier ». Elle n'a pas été gardée, et la même
  question a été recalculée.
- **Réutilisation de code : pas de gain mesurable ici.** Les trois questions cibles réussissent
  déjà au premier essai sans exemple : il n'y a rien à gagner. La réutilisation n'a pas dégradé
  les réponses (trois sur trois justes). Son intérêt reste à montrer sur des questions qui
  demandent plusieurs essais.
- **Une réponse fausse non signalée reste servie.** Le 01/12, un run sur 10 Go a mis en cache
  une réponse qui reprenait un constat inventé (« ventes 2018 ») : aucun garde-fou ne l'avait
  signalé à ce moment-là. Une fois le garde-fou ajouté, la même question renvoyait encore
  l'ancienne réponse, depuis le cache. Règle retenue : `CACHE_VERSION` (`src/agent_data/cache.py`)
  est incrémenté à chaque correction qui change les réponses, ce qui invalide tout le cache ; en
  démonstration, `uv run agent-data cache vider` fait de même.
