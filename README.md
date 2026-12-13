# SmartGrid Analytics

**Du stockage NoSQL des compteurs intelligents à l'informatique décisionnelle**
Projet du cours *Système informatique et Big Data Analytics*, Master 2 Data Science, IMSP.
Groupe : **IDONIYI Adébissi Rachidi**, **AKLESSO Kossi Bakpessi**.

Chaîne décisionnelle complète : compteurs simulés (option B, Bénin) → **Cassandra** + **Redis** →
**ETL Python incrémental** → **PostgreSQL** (staging, entrepôt en flocon, datamarts) → **Metabase**.

| Résultat | Valeur |
|---|---|
| Mesures demi-horaires 2025 | 8 708 678 dans Cassandra, 8 760 000 dans l'entrepôt après interpolation |
| Contrôles qualité ETL | 10 / 10 au vert, somme de contrôle des kWh exacte |
| Requête ROLLUP | 19,4 s sur le fait, 2,4 ms sur la vue matérialisée |
| Détection de fraude | 20 / 20 fraudes injectées retrouvées, aucun faux positif |

---

## 1. Prérequis

- Docker et Docker Compose v2
- Python 3.11 et `venv`
- Environ 3 Go de disque libre et 4 Go de RAM disponibles
- Optionnel : client `psql`, Google Chrome (captures et PDF), Graphviz (`dot`)

## 2. Installation

```bash
git clone <url-du-depot> smartgrid && cd smartgrid
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d cassandra redis postgres     # Cassandra met environ 1 min à être "healthy"
docker compose ps
```

| Service | Port hôte | Identifiants |
|---|---|---|
| Cassandra | 9042 | aucun |
| Redis | 6380 | aucun |
| PostgreSQL | 5434 | base `smartgrid`, utilisateur `smartgrid`, mot de passe `smartgrid` |
| Metabase | 3000 | `admin@smartgrid.local`, mot de passe `SmartGrid#2025` (environnement local de démonstration) |

Les ports 6380 et 5434 évitent les conflits avec un Redis ou un PostgreSQL déjà installés sur le poste.

## 3. Exécution pas à pas

```bash
export PGPASSWORD=smartgrid
PSQL="psql -h localhost -p 5434 -U smartgrid -d smartgrid -v ON_ERROR_STOP=1"

# 1) Données simulées (graine fixe : environ 35 s)
python data/generer_donnees.py --compteurs 500

# 2) Partie A - Cassandra (schéma, chargement de 8,7 M mesures en environ 7 min, requêtes Q1-Q4)
docker exec -i sg-cassandra cqlsh < cassandra/01_schema.cql
python cassandra/charger_cassandra.py
docker exec -i sg-cassandra cqlsh < cassandra/02_insertions.cql
docker exec -i sg-cassandra cqlsh < cassandra/03_requetes.cql

# 2 bis) Partie A - Redis (rejeu du flux temps réel, puis commandes)
python redis/temps_reel.py --jour 2025-01-21 --instant 20:30
python redis/executer_commandes.py            # ou : docker exec -i sg-redis redis-cli (commandes.redis)

# 3) Partie B - Entrepôt
$PSQL -f sql/staging/01_staging.sql -f sql/dw/01_ddl_dw.sql -f sql/dw/02_dim_date_temps.sql

# 4) Partie C - ETL incrémental (3 exécutions pour démontrer l'incrémental)
cd etl
python etl_main.py --jusqua 2025-06-30     # 1er semestre
python etl_main.py                         # reprend seul au 1er juillet (nouvelle version des tarifs : SCD2)
python etl_main.py                         # "Rien à charger : l'entrepôt est à jour."
cd ..
$PSQL -c "SELECT * FROM dw.etl_log"        # journal ; rapports qualité dans rapport/qualite/

# 5) Partie D - Datamarts, KPI, OLAP
$PSQL -f sql/dw/03_marts.sql -f sql/dw/04_kpi_objectifs.sql
for q in sql/olap/q*.sql; do $PSQL -f $q; done

# 6) Restitution Metabase (arrêter Cassandra libère de la RAM si besoin)
docker compose stop cassandra
docker compose --profile bi up -d metabase
python metabase/setup_metabase.py          # crée les 3 tableaux de bord et exporte metabase/export/
```

Ouvrir ensuite http://localhost:3000. Les liens publics des tableaux de bord sont dans
`metabase/export/liens.json`.

## 4. Organisation du dépôt

```
docker-compose.yml          infrastructure (Metabase dans le profil "bi")
docker/postgres-init/       création de la base Metabase et des schémas staging, dw, mart
data/generer_donnees.py     générateur ; sorties data/csv (référentiels), data/raw (flux), verite_terrain.json
cassandra/                  01_schema.cql (modèle justifié), 02_insertions.cql, 03_requetes.cql, charger_cassandra.py
redis/                      temps_reel.py, commandes.redis, executer_commandes.py
sql/staging/                couche staging
sql/dw/                     01 DDL entrepôt (flocon, partitions, SCD2, etl_log), 02 Dim_Date/Dim_Temps,
                            03 vues matérialisées et vues métier, 04 fiches KPI (objectifs, seuils)
sql/olap/                   Q1 ROLLUP, Q2 CUBE, Q3 CORR, Q4 RANK, Q5 fenêtre glissante, Q6 EXPLAIN ANALYZE
etl/                        config, extraction, transformation, chargement, qualite, etl_main (orchestrateur)
metabase/                   setup_metabase.py, export/ (JSON des tableaux de bord et questions)
powerbi/                    MODELE_POWERBI.md : relations, hiérarchies et mesures DAX (modèle à construire sous Windows)
docs/                       schémas Graphviz (architecture, modèle en flocon)
rapport/                    Rapport_SmartGrid_Analytics.pdf/.docx, Note_de_synthese_DG.pdf,
                            qualite/ (rapports ETL), captures/ (résultats), figures/,
                            build.py (génère les PDF et le DOCX à partir du HTML source)
```

## 5. Choix notables

- **Cassandra** : une table par requête ; partition `(id_compteur, jour)` pour borner la taille (48 lignes) ;
  chargement par batchs UNLOGGED mono-partition avec reprise des batchs en échec.
- **Entrepôt** : flocon (Client → TypeClient, Client → Zone → Région, Météo → Région) ; `fait_consommation`
  partitionnée par mois ; SCD2 sur `dim_compteur` (statut) et `dim_tarif` (prix).
- **ETL** : fenêtre incrémentale lue dans `etl_log`, traitement mensuel, interpolation des trous de 6 h maximum,
  détection des aberrantes, chargement idempotent (DELETE + COPY), 10 contrôles qualité.
- **Metabase et Power BI** : le développement a eu lieu sous Debian, où Power BI Desktop n'existe pas ; les tableaux de bord
  livrés sont ceux de Metabase. Le modèle Power BI (relations, hiérarchies, mesures DAX) est décrit dans
  `powerbi/MODELE_POWERBI.md` et se construit sous Windows à partir d'une sauvegarde de l'entrepôt.
- **Versions figées** : les images Docker sont référencées par leur empreinte (digest) dans `docker-compose.yml`
  et les bibliothèques Python par leur version dans `requirements.txt`.

## 6. Sauvegarde de l'entrepôt et génération du rapport

```bash
# Sauvegarde des schémas dw et mart (pour Power BI sous Windows) : restauration avec pg_restore
docker exec sg-postgres pg_dump -U smartgrid -d smartgrid -n dw -n mart -Fc -f /tmp/smartgrid_dw.dump
docker cp sg-postgres:/tmp/smartgrid_dw.dump .

# Régénération du rapport (PDF, DOCX) et de la note de synthèse
pip install -r rapport/requirements-rapport.txt     # + google-chrome, poppler-utils, libreoffice
python rapport/build.py
```

## 7. Arrêt et nettoyage

```bash
docker compose --profile bi down        # arrêt, données conservées dans les volumes
docker compose --profile bi down -v     # suppression complète des données
```
