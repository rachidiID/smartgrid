-- =====================================================================
-- SmartGrid Analytics - Couche 2 : zone de préparation (staging)
-- Copie brute des données extraites (Cassandra + CSV), sans transformation.
-- Types volontairement permissifs : le contrôle se fait à la transformation.
-- Tables vidées (TRUNCATE) à chaque exécution de l'ETL.
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS staging;
SET search_path = staging;

-- Extraites de Cassandra
CREATE UNLOGGED TABLE IF NOT EXISTS stg_mesures (
  id_compteur text, horodatage timestamp, kwh double precision, tension double precision,
  run_id int
);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_coupures (
  id_evenement text, code_region text, code_zone text, quartier text,
  heure_debut timestamp, heure_fin timestamp, duree_minutes int,
  nb_clients_impactes int, cause text, run_id int
);

-- Référentiels CSV
CREATE UNLOGGED TABLE IF NOT EXISTS stg_regions (code_region text, nom_region text, chef_lieu text, climat text);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_zones (code_zone text, quartier text, commune text, code_region text, latitude double precision, longitude double precision);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_types_client (code_type text, libelle text, code_tarif text, kva_min int, kva_max int);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_clients (id_client text, nom_client text, code_type text, code_zone text, adresse text, telephone text, date_souscription date, puissance_kva int, code_tarif text);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_compteurs (id_compteur text, id_client text, modele text, date_pose date, statut text);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_compteurs_changements (id_compteur text, date_effet date, ancien_statut text, nouveau_statut text, motif text);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_tarifs (code_tarif text, libelle text, code_type text, prix_kwh_hp numeric, prix_kwh_hc numeric, date_effet date);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_meteo (commune text, code_region text, date date, heure int, temperature numeric, humidite int, precipitations_mm numeric);
CREATE UNLOGGED TABLE IF NOT EXISTS stg_facturation_2024 (id_client text, mois text, kwh_facture numeric);
