# Brancher l'agent sur une plateforme de données

Point (f) de la réunion du 23/10 : *plateformes de données et abonnements existants chez
Wavestone*. Le questionnaire n'a pas été envoyé : cette note ne part donc pas de vos
plateformes, mais de ce que l'agent suppose aujourd'hui et de ce qu'il faudrait changer pour
chacune des grandes plateformes du marché. Elle se termine par les questions qui permettront
de choisir.

> Les noms et le périmètre des offres citées évoluent vite. Ils sont donnés tels que nous les
> connaissions fin 2026 : vérifiez-les au moment du choix.

## Ce que l'agent suppose aujourd'hui

| Hypothèse | Où dans le code | Conséquence |
|---|---|---|
| Les données sont des **fichiers CSV** sur le poste | `profiling/profiler.py`, `sandbox/runner.py` (`MountedDataset`) | Une table d'entrepôt doit d'abord devenir un fichier. |
| Le LLM ne voit **que le profil** (une ligne par colonne) | `profiling/`, [ADR 0002](adr/0002-profil-seul-visible.md) | Ne dépend pas du volume ni de l'endroit où sont les données. |
| Le code généré tourne dans un **conteneur Docker** (2 Go, 2 cœurs, sans réseau) | `sandbox/`, [ADR 0003](adr/0003-code-as-action-sandbox.md) | Le calcul se fait là où sont les fichiers. |
| Les sorties suivent un **contrat JSON** (tables, constats, figures) | `schemas.py`, [ADR 0004](adr/0004-contrat-artefacts-json.md) | La critique, la synthèse et l'évaluation ne savent rien de la source. |
| Le LLM est **local** (Ollama), mais l'interface accepte un fournisseur distant | `llm/client.py`, `LLM_PROVIDER` | Changer de fournisseur ne touche pas au code appelant. |

Le contrat JSON est ce qui rend l'agent portable : seul l'étage 1 (profil, code, exécution)
dépend de la source. L'étage 2 (critique, synthèse) et le golden dataset restent identiques
quel que soit le branchement.

## Trois branchements, du plus simple au plus intégré

### A. Extraction : la plateforme exporte, l'agent lit un fichier

La plateforme exporte la table ou la vue utile en Parquet ou en CSV dans un dossier que l'agent
lit. Rien ne change dans l'architecture.

- **À coder** : la lecture du Parquet. Le profilage DuckDB et la consigne au générateur de code
  sont prévus pour du CSV ; DuckDB lit le Parquet nativement (`read_parquet`), ce qui en fait une
  petite modification. Le Parquet est aussi plus rapide : sur nos mesures, le même calcul passe
  de ~1 s par Go de CSV à moins de 0,1 s ([scalabilite.md](scalabilite.md)).
- **Adapté à** : un POC, des volumes de quelques Go, des données qui changent peu.
- **Limite** : une copie des données sort de la plateforme, avec ses droits d'accès d'origine
  perdus. Le volume reste borné par le disque du poste.

### B. Calcul poussé dans l'entrepôt : le LLM écrit du SQL, l'entrepôt l'exécute

Les données ne bougent plus. Le profil est calculé par des requêtes d'agrégation sur la table
(même principe que le profil DuckDB actuel : comptes, bornes, quantiles, modalités sur un
échantillon), le générateur écrit du SQL au lieu de Python, et l'entrepôt l'exécute.

- **À coder** : un profileur SQL, un générateur SQL (prompt et validation), un exécuteur qui
  remplace le sandbox Docker et range le résultat dans le même contrat JSON.
- **Le sandbox change de forme** : un compte en lecture seule, limité aux schémas autorisés ;
  un délai maximal par requête ; une limite de lignes renvoyées ; un plafond de coût par requête
  quand la plateforme le permet. Ce sont les mêmes garde-fous qu'aujourd'hui (pas d'écriture,
  pas de réseau, ressources bornées), portés par la plateforme.
- **Adapté à** : des volumes de dizaines de Go et plus, des données vivantes, des droits d'accès
  à respecter.
- **Limite** : le SQL couvre bien les agrégats, comparaisons, évolutions, classements, filtres,
  contrôles qualité et jointures (7 des 11 catégories du golden dataset ; les autres sont
  surtout des refus et des pièges, qui se jouent au plan). Les corrélations simples existent en
  SQL, les modèles restent plus simples en Python : un mode mixte (agrégation SQL, puis petit
  calcul Python sur le résultat) les couvre.

### C. Agent déployé dans la plateforme

L'agent tourne comme un job ou une application de la plateforme ; le LLM est celui qu'elle sert.

- **À coder** : un client LLM pour le service de modèles de la plateforme (l'interface
  `LLMClient` le prévoit), et le sandbox remplacé par le calcul de la plateforme (branchement B).
- **Adapté à** : une mise en production, quand la plateforme est déjà le point d'entrée des
  utilisateurs.
- **Limite** : le choix « modèles locaux, aucune donnée ne sort » ([ADR 0001](adr/0001-modeles-locaux.md))
  devient « aucune donnée ne sort de la plateforme » : à valider avec la sécurité du client.

## Par plateforme

| Plateforme | Lire les données (A, B) | Exécuter le calcul (B) | Servir le LLM (C) | Assistant natif comparable |
|---|---|---|---|---|
| **Databricks** | Export Delta ou Parquet ; connecteur SQL Python | SQL warehouse, compte de service en lecture seule (Unity Catalog) | Model Serving (modèles ouverts ou externes) | AI/BI Genie |
| **Snowflake** | Export via stage ; connecteur Python | Entrepôt virtuel dédié, rôle en lecture seule, délai par requête | Cortex (fonctions LLM) | Cortex Analyst, Cortex Agents |
| **Microsoft Fabric** | OneLake (Delta, Parquet) | Point de terminaison SQL du lakehouse ou de l'entrepôt | Azure OpenAI / Azure AI Foundry | Fabric Data Agent |
| **Google BigQuery** | Export Parquet vers Cloud Storage ; client Python | Requêtes avec plafond d'octets facturés par requête | Vertex AI | Gemini dans BigQuery |
| **PostgreSQL, SQL Server…** (base classique) | Export ou lecture directe | Réplica en lecture seule, `statement_timeout` | — | — |

Le « Microsoft Data Agent » cité comme architecture de référence au lancement du projet
correspond à l'assistant natif de Fabric : notre architecture en reprend le principe (plan,
exécution, restitution), en local et avec une évaluation reproductible.

## Agent maison ou assistant natif ?

Chaque grande plateforme propose désormais un assistant qui répond en langage naturel sur ses
tables. La question n'est donc pas seulement « comment brancher l'agent », mais aussi
« faut-il l'agent ». Les critères de notre état de l'art s'appliquent :

| Critère | Agent de ce dépôt | Assistant natif |
|---|---|---|
| Open source, maîtrise du code | Oui | Non |
| Testabilité | Golden dataset de 56 questions, métriques, garde-fous journalisés | Selon l'outil ; souvent peu d'accès aux étapes intermédiaires |
| Exécution locale, données qui ne sortent pas | Oui (modèles locaux) | Non, mais les données restent dans la plateforme |
| Coûts | Matériel ou GPU loué, sans coût par question ([finops](finops/README.md)) | Inclus dans la licence ou facturé à l'usage |
| Intégration (droits, catalogue, interface) | À construire | Native |

**Recommandation.** Le golden dataset et ses métriques (`docs/eval/`) ne dépendent pas de
l'agent : ils prennent une question et notent une réponse. Ils peuvent servir à évaluer un
assistant natif sur les mêmes questions et les mêmes faits attendus. C'est le moyen le plus
direct de trancher, client par client, entre l'agent maison et l'offre de la plateforme.

## Effort indicatif

| Branchement | Ce qui change | Ordre de grandeur |
|---|---|---|
| A. Extraction Parquet | Profilage et consigne de code pour le Parquet | Quelques jours |
| B. Calcul dans l'entrepôt | Profileur SQL, générateur SQL, exécuteur avec garde-fous, golden rejoué | Quelques semaines |
| C. Déploiement dans la plateforme | B, plus un client LLM et l'industrialisation (droits, supervision) | Un à deux mois |

Estimations pour une seule plateforme, à partir du code actuel, hors délais d'accès aux
environnements du client.

## Questions pour choisir

1. Quelles plateformes vos clients utilisent-ils le plus pour ce type de besoin ?
2. Les données visées peuvent-elles être copiées hors de la plateforme (branchement A) ?
3. Un LLM servi par la plateforme ou par un cloud est-il acceptable, ou faut-il rester local ?
4. Les licences en place incluent-elles déjà l'assistant natif ? Avec quel retour d'usage ?
5. Quel volume et quelle fraîcheur de données pour le premier cas d'usage ?
