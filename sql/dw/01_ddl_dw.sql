-- =====================================================================
-- SmartGrid Analytics - Couche 3 : entrepôt de données (schéma dw)
-- Modèle en flocon - 2 tables de faits + 1 fait d'historique
--
--   Dim_Date   Dim_Temps   Dim_Compteur(SCD2)   Dim_Tarif(SCD2)   Dim_Météo -> Dim_Région
--        \         |            |                    |               |
--         +----- FAIT_CONSOMMATION (snapshot périodique, grain 30 min) ----+
--                               |
--                         Dim_Client -> Dim_TypeClient
--                               |
--                           Dim_Zone -> Dim_Région
--
--   FAIT_INCIDENTS (transactionnel, 1 ligne = 1 coupure) -> Dim_Zone, Dim_Date, Dim_Temps
--   FAIT_FACTURATION_MENSUELLE (historique 2024, ancien SI) -> Dim_Client, Dim_Date
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS dw;
SET search_path = dw;

-- ---------------------------------------------------------------------
-- Dimensions conformes temporelles
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_date (
  id_date         integer PRIMARY KEY,            -- clé intelligente AAAAMMJJ
  date_complete   date    NOT NULL UNIQUE,
  jour            smallint NOT NULL,              -- 1..31
  jour_semaine    smallint NOT NULL,              -- 1 = lundi .. 7 = dimanche (ISO)
  nom_jour        varchar(10) NOT NULL,
  semaine_iso     smallint NOT NULL,
  annee_iso       smallint NOT NULL,
  debut_semaine   date     NOT NULL,              -- lundi de la semaine (axe des analyses hebdo)
  mois            smallint NOT NULL,
  nom_mois        varchar(10) NOT NULL,
  annee_mois      char(7)  NOT NULL,              -- '2025-03'
  trimestre       smallint NOT NULL,
  libelle_trimestre char(7) NOT NULL,             -- '2025-T1'
  semestre        smallint NOT NULL,
  annee           smallint NOT NULL,
  jour_ouvre      boolean  NOT NULL,
  jour_ferie      boolean  NOT NULL,
  nom_ferie       varchar(40),
  saison          varchar(30) NOT NULL            -- calendrier climatique côtier béninois
);

CREATE TABLE IF NOT EXISTS dim_temps (
  id_temps         smallint PRIMARY KEY,          -- 0..47 (demi-heure de la journée)
  heure_debut      time     NOT NULL,
  heure_fin        time     NOT NULL,
  heure            smallint NOT NULL,
  minute           smallint NOT NULL,
  libelle          char(11) NOT NULL,             -- '19:00-19:30'
  tranche          varchar(15) NOT NULL,          -- Nuit, Matin, Après-midi, Pointe soir, Soirée
  ordre_tranche    smallint NOT NULL,
  est_heure_pleine boolean  NOT NULL,             -- HP 06:00-22:00 / HC 22:00-06:00
  est_pointe       boolean  NOT NULL
);

-- ---------------------------------------------------------------------
-- Hiérarchie géographique (flocon) : Zone -> Région
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_region (
  id_region    smallserial PRIMARY KEY,
  code_region  char(3)     NOT NULL UNIQUE,
  nom_region   varchar(30) NOT NULL,              -- département
  chef_lieu    varchar(30) NOT NULL,
  climat       varchar(15) NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_zone (
  id_zone      serial      PRIMARY KEY,
  code_zone    varchar(10) NOT NULL UNIQUE,
  quartier     varchar(40) NOT NULL,
  commune      varchar(30) NOT NULL,
  id_region    smallint    NOT NULL REFERENCES dim_region(id_region),
  latitude     numeric(8,5),
  longitude    numeric(8,5)
);

-- ---------------------------------------------------------------------
-- Clients (flocon) : Client -> TypeClient, Client -> Zone
-- SCD type 1 (corrections écrasées : nom, téléphone...)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_type_client (
  id_type_client  smallserial PRIMARY KEY,
  code_type       char(3)     NOT NULL UNIQUE,
  segment         varchar(20) NOT NULL,           -- ménage, commerce, industrie, administration
  niveau_tension  varchar(4)  NOT NULL,           -- BT / MT
  kva_min         int,
  kva_max         int
);

CREATE TABLE IF NOT EXISTS dim_client (
  id_client_sk      serial      PRIMARY KEY,      -- clé de substitution
  id_client         varchar(10) NOT NULL UNIQUE,  -- clé naturelle (SI clientèle)
  nom_client        varchar(80) NOT NULL,
  id_type_client    smallint    NOT NULL REFERENCES dim_type_client(id_type_client),
  id_zone           integer     NOT NULL REFERENCES dim_zone(id_zone),
  adresse           varchar(120),
  date_souscription date,
  puissance_kva     int,
  code_tarif        varchar(10) NOT NULL,
  date_maj          timestamp   NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- Compteurs : SCD type 2 sur le statut
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_compteur (
  sk_compteur   serial      PRIMARY KEY,
  id_compteur   varchar(10) NOT NULL,             -- clé naturelle (répétée par version)
  id_client     varchar(10) NOT NULL,
  modele        varchar(30) NOT NULL,
  date_pose     date        NOT NULL,
  statut        varchar(15) NOT NULL
                CHECK (statut IN ('actif','en_maintenance','en_panne','suspendu','resilie')),
  motif_changement varchar(60),
  date_debut    date        NOT NULL,
  date_fin      date        NOT NULL DEFAULT DATE '9999-12-31',
  est_courant   boolean     NOT NULL DEFAULT true,
  CHECK (date_fin >= date_debut)
);
-- Une seule version courante par compteur
CREATE UNIQUE INDEX IF NOT EXISTS ux_compteur_courant ON dim_compteur(id_compteur) WHERE est_courant;
CREATE INDEX IF NOT EXISTS ix_compteur_validite ON dim_compteur(id_compteur, date_debut, date_fin);

-- ---------------------------------------------------------------------
-- Tarifs : SCD type 2 sur les prix
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_tarif (
  sk_tarif       serial       PRIMARY KEY,
  code_tarif     varchar(10)  NOT NULL,
  libelle        varchar(60)  NOT NULL,
  id_type_client smallint     REFERENCES dim_type_client(id_type_client),
  prix_kwh_hp    numeric(8,2) NOT NULL CHECK (prix_kwh_hp > 0),   -- FCFA / kWh
  prix_kwh_hc    numeric(8,2) NOT NULL CHECK (prix_kwh_hc > 0),
  date_debut     date         NOT NULL,           -- = date d'effet
  date_fin       date         NOT NULL DEFAULT DATE '9999-12-31',
  est_courant    boolean      NOT NULL DEFAULT true,
  CHECK (date_fin >= date_debut)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_tarif_courant ON dim_tarif(code_tarif) WHERE est_courant;
CREATE UNIQUE INDEX IF NOT EXISTS ux_tarif_version ON dim_tarif(code_tarif, date_debut);

-- ---------------------------------------------------------------------
-- Météo : rattachée par région (station), date et heure
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_meteo (
  id_meteo          serial       PRIMARY KEY,
  id_region         smallint     NOT NULL REFERENCES dim_region(id_region),
  id_date           integer      NOT NULL REFERENCES dim_date(id_date),
  heure             smallint     NOT NULL CHECK (heure BETWEEN 0 AND 23),
  temperature       numeric(4,1) NOT NULL,
  humidite          smallint     NOT NULL,
  precipitations_mm numeric(5,1) NOT NULL DEFAULT 0,
  classe_temperature varchar(12) NOT NULL,        -- < 24, 24-27, 27-30, 30-33, >= 33 °C
  categorie         varchar(20)  NOT NULL,        -- Pluvieux, Très chaud, Chaud, Sec (harmattan), Doux
  UNIQUE (id_region, id_date, heure)
);

-- ---------------------------------------------------------------------
-- FAIT_CONSOMMATION : snapshot périodique, grain = 1 compteur x 1 demi-heure
-- Partitionné par mois (RANGE sur id_date AAAAMMJJ)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fait_consommation (
  id_date          integer   NOT NULL REFERENCES dim_date(id_date),
  id_temps         smallint  NOT NULL REFERENCES dim_temps(id_temps),
  sk_compteur      integer   NOT NULL REFERENCES dim_compteur(sk_compteur),
  id_client_sk     integer   NOT NULL REFERENCES dim_client(id_client_sk),
  sk_tarif         integer   NOT NULL REFERENCES dim_tarif(sk_tarif),
  id_meteo         integer   REFERENCES dim_meteo(id_meteo),
  kwh              numeric(10,4) NOT NULL CHECK (kwh >= 0),
  montant_estime   numeric(12,2) NOT NULL,        -- FCFA = kwh x prix (HP ou HC)
  est_heure_pleine boolean   NOT NULL,
  code_qualite     char(1)   NOT NULL DEFAULT 'M' -- M mesurée, I interpolée, C corrigée (aberrante)
                   CHECK (code_qualite IN ('M','I','C')),
  PRIMARY KEY (id_date, id_temps, sk_compteur)
) PARTITION BY RANGE (id_date);

-- Partitions mensuelles 2025 + partition par défaut (filet de sécurité)
DO $$
DECLARE d date := DATE '2025-01-01';
BEGIN
  WHILE d < DATE '2026-01-01' LOOP
    EXECUTE format(
      'CREATE TABLE IF NOT EXISTS dw.fait_consommation_%s PARTITION OF dw.fait_consommation
         FOR VALUES FROM (%s) TO (%s)',
      to_char(d, 'YYYY_MM'), to_char(d, 'YYYYMMDD'),
      to_char(d + INTERVAL '1 month', 'YYYYMMDD'));
    d := d + INTERVAL '1 month';
  END LOOP;
END $$;
CREATE TABLE IF NOT EXISTS fait_consommation_defaut PARTITION OF fait_consommation DEFAULT;

-- Index propagés à chaque partition
CREATE INDEX IF NOT EXISTS ix_fc_compteur_date ON fait_consommation (sk_compteur, id_date);
CREATE INDEX IF NOT EXISTS ix_fc_client        ON fait_consommation (id_client_sk);

-- ---------------------------------------------------------------------
-- FAIT_INCIDENTS : transactionnel, grain = 1 coupure
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fait_incidents (
  id_incident         serial      PRIMARY KEY,
  id_evenement        varchar(12) NOT NULL UNIQUE,    -- dimension dégénérée
  id_date             integer     NOT NULL REFERENCES dim_date(id_date),
  id_temps            smallint    NOT NULL REFERENCES dim_temps(id_temps),
  id_zone             integer     NOT NULL REFERENCES dim_zone(id_zone),
  id_meteo            integer     REFERENCES dim_meteo(id_meteo),
  heure_debut         timestamp   NOT NULL,
  heure_fin           timestamp   NOT NULL,
  duree_minutes       integer     NOT NULL CHECK (duree_minutes >= 0),
  nb_clients_impactes integer     NOT NULL CHECK (nb_clients_impactes >= 0),
  minutes_clients     bigint GENERATED ALWAYS AS (duree_minutes::bigint * nb_clients_impactes) STORED,
  cause               varchar(40)
);
CREATE INDEX IF NOT EXISTS ix_fi_zone_date ON fait_incidents (id_zone, id_date);

-- ---------------------------------------------------------------------
-- FAIT_FACTURATION_MENSUELLE : historique de l'ancien SI (relevés mensuels)
-- Sert de référence N-1 (2024) aux indicateurs de tendance.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fait_facturation_mensuelle (
  id_date       integer NOT NULL REFERENCES dim_date(id_date),   -- 1er jour du mois
  id_client_sk  integer NOT NULL REFERENCES dim_client(id_client_sk),
  kwh_facture   numeric(12,2) NOT NULL,
  source        varchar(20) NOT NULL DEFAULT 'ANCIEN_SI',
  PRIMARY KEY (id_date, id_client_sk)
);

-- ---------------------------------------------------------------------
-- Pilotage de l'ETL
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etl_log (
  id_run            serial      PRIMARY KEY,
  debut_execution   timestamp   NOT NULL DEFAULT now(),
  fin_execution     timestamp,
  periode_debut     date        NOT NULL,       -- fenêtre de données traitée
  periode_fin       date        NOT NULL,
  statut            varchar(10) NOT NULL DEFAULT 'EN_COURS'
                    CHECK (statut IN ('EN_COURS','SUCCES','ECHEC')),
  nb_lignes_source  bigint,                     -- mesures lues dans Cassandra
  nb_lignes_staging bigint,
  nb_lignes_cible   bigint,                     -- lignes insérées dans fait_consommation
  nb_interpolees    bigint,
  nb_aberrantes     bigint,
  kwh_source        numeric(16,4),              -- somme de contrôle
  kwh_cible         numeric(16,4),
  taux_manquants    numeric(6,4),
  nb_incidents      int,
  message           text
);

CREATE TABLE IF NOT EXISTS etl_qualite (
  id_run       int  REFERENCES etl_log(id_run),
  controle     varchar(60) NOT NULL,
  valeur       numeric,
  seuil        varchar(30),
  resultat     varchar(8) CHECK (resultat IN ('OK','ALERTE','KO')),
  commentaire  text,
  PRIMARY KEY (id_run, controle)
);
