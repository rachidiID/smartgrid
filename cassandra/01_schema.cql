-- =====================================================================
-- SmartGrid Analytics - Partie A : modèle Cassandra guidé par les requêtes
-- Exécution : docker exec -i sg-cassandra cqlsh < cassandra/01_schema.cql
-- =====================================================================
-- Principe : en Cassandra, on ne modélise pas des entités mais des
-- requêtes. Chaque requête Qx a SA table, dont la clé de partition
-- correspond exactement aux critères d'égalité de la requête, et la clé
-- de clustering à l'ordre de tri attendu. Les données sont donc
-- volontairement dupliquées (dénormalisation) : on paie en stockage
-- pour obtenir des lectures en une seule partition (O(1) en réseau).
-- =====================================================================

-- Développement : 1 nœud, facteur de réplication 1.
-- Production : NetworkTopologyStrategy {'dc-benin': 3} + QUORUM.
CREATE KEYSPACE IF NOT EXISTS smartgrid
  WITH replication = {'class': 'SimpleStrategy', 'replication_factor': 1}
  AND durable_writes = true;

USE smartgrid;

-- ---------------------------------------------------------------------
-- Q1 : courbe de charge d'un compteur pour une journée donnée
--   SELECT * FROM mesures_par_compteur_jour
--   WHERE id_compteur = ? AND jour = ?;
-- Clé de partition composite (id_compteur, jour) :
--   * une partition = 1 compteur x 1 jour = 48 lignes (~2 Ko), taille
--     bornée et constante quel que soit l'historique accumulé ;
--   * avec id_compteur seul, la partition grossirait sans fin :
--     17 520 lignes/an, 175 000 en 10 ans, avec des partitions
--     "chaudes", des compactions et réparations coûteuses et un
--     dépassement des seuils recommandés (~100 Mo / 100 000 cellules) ;
--   * le découpage temporel (bucketing par jour) répartit aussi
--     l'écriture sur tout l'anneau : chaque jour crée de nouvelles
--     partitions, réparties par hachage Murmur3 sur les nœuds.
-- Clustering horodatage ASC : la courbe est stockée triée sur disque,
--   la lecture est séquentielle et déjà ordonnée (pas de tri côté client).
-- TimeWindowCompactionStrategy : adaptée aux séries temporelles
--   immuables (les SSTables d'une même fenêtre sont compactées ensemble).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS mesures_par_compteur_jour (
  id_compteur  text,
  jour         date,
  horodatage   timestamp,
  kwh          double,
  tension      double,
  PRIMARY KEY ((id_compteur, jour), horodatage)
) WITH CLUSTERING ORDER BY (horodatage ASC)
  AND compaction = {'class': 'TimeWindowCompactionStrategy',
                    'compaction_window_unit': 'DAYS',
                    'compaction_window_size': 7}
  AND comment = 'Q1 - courbe de charge journalière d''un compteur (48 points)';

-- ---------------------------------------------------------------------
-- Q2 : liste des compteurs d'une zone avec leur type de client
--   SELECT * FROM compteurs_par_zone WHERE code_zone = ?;
-- Partition = zone : toutes les informations utiles à l'écran "zone"
--   sont lues en une seule partition. Le type de client, le nom et la
--   commune sont dupliqués ici (pas de jointure possible en CQL).
-- Clustering (type_client, id_compteur) : résultat regroupé par segment
--   et permet en plus "WHERE code_zone = ? AND type_client = ?".
-- Taille : quelques milliers de compteurs par quartier en production,
--   ce qui reste très en deçà des limites d'une partition.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compteurs_par_zone (
  code_zone    text,
  type_client  text,
  id_compteur  text,
  id_client    text,
  nom_client   text,
  quartier     text,
  commune      text,
  code_region  text,
  modele       text,
  statut       text,
  puissance_kva int,
  PRIMARY KEY ((code_zone), type_client, id_compteur)
) WITH CLUSTERING ORDER BY (type_client ASC, id_compteur ASC)
  AND comment = 'Q2 - compteurs d''une zone avec leur type de client';

-- ---------------------------------------------------------------------
-- Q3 : coupures survenues un jour donné dans une région, triées par heure
--   SELECT * FROM coupures_par_region_jour
--   WHERE code_region = ? AND jour = ?;
-- Partition (code_region, jour) : même logique de bucketing temporel que
--   Q1 ; une région seule accumulerait toutes les coupures depuis
--   l'origine (partition non bornée et "chaude" pour Cotonou).
-- Clustering (heure_debut ASC, id_evenement) : tri chronologique natif ;
--   id_evenement garantit l'unicité de deux coupures simultanées.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS coupures_par_region_jour (
  code_region         text,
  jour                date,
  heure_debut         timestamp,
  id_evenement        text,
  code_zone           text,
  quartier            text,
  heure_fin           timestamp,
  duree_minutes       int,
  nb_clients_impactes int,
  cause               text,
  PRIMARY KEY ((code_region, jour), heure_debut, id_evenement)
) WITH CLUSTERING ORDER BY (heure_debut ASC, id_evenement ASC)
  AND comment = 'Q3 - coupures d''un jour dans une région, triées par heure';

-- ---------------------------------------------------------------------
-- Q4 : consommation journalière d'un client sur un mois
--   SELECT * FROM conso_journaliere_client
--   WHERE id_client = ? AND mois = '2025-03';
-- Partition (id_client, mois) : 28 à 31 lignes par partition ; le mois
--   est le "bucket" naturel de la facturation. Table d'agrégats
--   pré-calculés (écrite par le flux d'ingestion) : Cassandra ne sait pas
--   faire de GROUP BY efficace sur une autre partition que celle lue.
-- Clustering jour ASC : les 31 jours sont lus dans l'ordre.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conso_journaliere_client (
  id_client    text,
  mois         text,
  jour         date,
  id_compteur  text,
  kwh_total    double,
  kwh_hp       double,
  kwh_hc       double,
  nb_mesures   int,
  PRIMARY KEY ((id_client, mois), jour)
) WITH CLUSTERING ORDER BY (jour ASC)
  AND comment = 'Q4 - consommation journalière d''un client sur un mois';

-- ---------------------------------------------------------------------
-- Table complémentaire : journal des événements d'un compteur
-- (coupures vécues, retours de tension, alertes de surconsommation).
-- Utile au support client et au drill-through ; partition par mois.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS evenements_par_compteur (
  id_compteur     text,
  mois            text,
  horodatage      timestamp,
  id_evenement    text,
  type_evenement  text,
  detail          text,
  PRIMARY KEY ((id_compteur, mois), horodatage, id_evenement)
) WITH CLUSTERING ORDER BY (horodatage DESC, id_evenement ASC)
  AND comment = 'Événements d''un compteur, du plus récent au plus ancien';
