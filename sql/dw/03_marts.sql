-- =====================================================================
-- SmartGrid Analytics - Couche 4 : datamarts (vues matérialisées)
-- et modèle sémantique (vues métier consommées par Metabase)
-- Les vues matérialisées sont rafraîchies par l'ETL après chaque chargement
-- (ordre alphabétique = ordre des dépendances).
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS mart;
SET search_path = mart, dw;

DROP VIEW IF EXISTS mart.v_kpi_tableau, mart.v_kpi_annuel, mart.v_kpi_mensuel,
  mart.v_compteurs_suspects, mart.v_client, mart.v_incidents, mart.v_courbe_charge,
  mart.v_conso_jour CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mart.mv_suspects_hebdo, mart.mv_meteo_conso_jour,
  mart.mv_qualite_service_zone, mart.mv_profil_horaire, mart.mv_conso_mensuelle_zone,
  mart.mv_conso_jour_client CASCADE;

-- ---------------------------------------------------------------------
-- Vue client dénormalisée (aplatit le flocon Client -> Type, Zone -> Région)
-- ---------------------------------------------------------------------
CREATE VIEW mart.v_client AS
SELECT c.id_client_sk, c.id_client, c.nom_client, t.code_type, t.segment, t.niveau_tension,
       c.puissance_kva, c.code_tarif, z.id_zone, z.code_zone, z.quartier, z.commune,
       r.id_region, r.code_region, r.nom_region, z.latitude, z.longitude,
       cp.id_compteur, cp.modele, cp.statut AS statut_compteur
FROM dw.dim_client c
JOIN dw.dim_type_client t USING (id_type_client)
JOIN dw.dim_zone z USING (id_zone)
JOIN dw.dim_region r USING (id_region)
LEFT JOIN dw.dim_compteur cp ON cp.id_client = c.id_client AND cp.est_courant;

-- ---------------------------------------------------------------------
-- MV 1 (socle) : consommation journalière par client (8,76 M -> 182 500 lignes)
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW mart.mv_conso_jour_client AS
SELECT f.id_date, f.id_client_sk,
       sum(f.kwh)                                         AS kwh,
       sum(f.kwh) FILTER (WHERE f.est_heure_pleine)       AS kwh_hp,
       sum(f.kwh) FILTER (WHERE NOT f.est_heure_pleine)   AS kwh_hc,
       sum(f.kwh) FILTER (WHERE t.est_pointe)             AS kwh_pointe,
       max(f.kwh)                                         AS kwh_max_30min,
       sum(f.montant_estime)                              AS montant,
       count(*)                                           AS nb_mesures,
       count(*) FILTER (WHERE f.code_qualite <> 'M')      AS nb_corrigees,
       count(*) FILTER (WHERE f.kwh = 0)                  AS nb_zero
FROM dw.fait_consommation f
JOIN dw.dim_temps t USING (id_temps)
GROUP BY f.id_date, f.id_client_sk;
CREATE UNIQUE INDEX ON mart.mv_conso_jour_client (id_date, id_client_sk);
CREATE INDEX ON mart.mv_conso_jour_client (id_client_sk);

CREATE VIEW mart.v_conso_jour AS
SELECT d.date_complete, d.annee, d.trimestre, d.mois, d.annee_mois, d.debut_semaine,
       d.jour_ouvre, d.jour_ferie, d.saison, c.*, j.kwh, j.kwh_hp, j.kwh_hc, j.kwh_pointe,
       j.kwh_max_30min, j.montant, j.nb_mesures, j.nb_corrigees, j.nb_zero
FROM mart.mv_conso_jour_client j
JOIN dw.dim_date d USING (id_date)
JOIN mart.v_client c USING (id_client_sk);

-- ---------------------------------------------------------------------
-- MV 2 (datamart Commercial) : conso mensuelle par zone et segment
-- Construite directement sur le fait : sert à mesurer le gain de la
-- requête OLAP 1 (ROLLUP) avec / sans vue matérialisée.
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW mart.mv_conso_mensuelle_zone AS
SELECT d.annee, d.trimestre, d.mois, d.annee_mois,
       r.nom_region, z.commune, z.quartier, z.code_zone, tc.segment,
       sum(f.kwh)                                         AS kwh,
       sum(f.kwh) FILTER (WHERE f.est_heure_pleine)       AS kwh_hp,
       sum(f.kwh) FILTER (WHERE NOT f.est_heure_pleine)   AS kwh_hc,
       sum(f.montant_estime)                              AS montant,
       count(DISTINCT f.id_client_sk)                     AS nb_clients
FROM dw.fait_consommation f
JOIN dw.dim_date d          USING (id_date)
JOIN dw.dim_client c        USING (id_client_sk)
JOIN dw.dim_type_client tc  USING (id_type_client)
JOIN dw.dim_zone z          USING (id_zone)
JOIN dw.dim_region r        USING (id_region)
GROUP BY d.annee, d.trimestre, d.mois, d.annee_mois, r.nom_region, z.commune, z.quartier,
         z.code_zone, tc.segment;
CREATE UNIQUE INDEX ON mart.mv_conso_mensuelle_zone (annee_mois, code_zone, segment);

-- ---------------------------------------------------------------------
-- MV 3 : profil de charge moyen (kWh par compteur et par demi-heure)
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW mart.mv_profil_horaire AS
SELECT tc.segment, d.saison,
       CASE WHEN d.jour_ouvre THEN 'Jour ouvré' ELSE 'Week-end / férié' END AS type_jour,
       t.id_temps, t.libelle, t.heure, t.tranche, t.ordre_tranche, t.est_heure_pleine,
       sum(f.kwh) / count(*)      AS kwh_moyen_30min,
       sum(f.kwh)                 AS kwh_total,
       count(*)                   AS nb_mesures
FROM dw.fait_consommation f
JOIN dw.dim_date d          USING (id_date)
JOIN dw.dim_temps t         USING (id_temps)
JOIN dw.dim_client c        USING (id_client_sk)
JOIN dw.dim_type_client tc  USING (id_type_client)
GROUP BY tc.segment, d.saison, 3, t.id_temps, t.libelle, t.heure, t.tranche,
         t.ordre_tranche, t.est_heure_pleine;

-- ---------------------------------------------------------------------
-- MV 4 (datamart Technique) : qualité de service par zone (SAIDI / SAIFI)
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW mart.mv_qualite_service_zone AS
WITH clients AS (
  SELECT id_zone, count(*) AS nb_clients FROM dw.dim_client GROUP BY id_zone
), inc AS (
  SELECT i.id_zone, d.annee, count(*) AS nb_coupures,
         sum(i.duree_minutes) AS duree_totale_min, avg(i.duree_minutes) AS duree_moyenne_min,
         sum(i.minutes_clients) AS minutes_clients, sum(i.nb_clients_impactes) AS clients_impactes
  FROM dw.fait_incidents i JOIN dw.dim_date d USING (id_date)
  GROUP BY i.id_zone, d.annee
)
SELECT r.nom_region, z.commune, z.quartier, z.code_zone, z.latitude, z.longitude,
       coalesce(inc.annee, 2025) AS annee, cl.nb_clients,
       coalesce(inc.nb_coupures, 0) AS nb_coupures,
       round(coalesce(inc.duree_moyenne_min, 0), 1) AS duree_moyenne_min,
       coalesce(inc.minutes_clients, 0) AS minutes_clients,
       round(coalesce(inc.minutes_clients, 0)::numeric / cl.nb_clients, 1)  AS saidi_min_client,
       round(coalesce(inc.clients_impactes, 0)::numeric / cl.nb_clients, 2) AS saifi_coupures_client
FROM dw.dim_zone z
JOIN dw.dim_region r USING (id_region)
JOIN clients cl USING (id_zone)
LEFT JOIN inc USING (id_zone);

-- ---------------------------------------------------------------------
-- MV 5 : effet météo (journalier, par région et segment)
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW mart.mv_meteo_conso_jour AS
WITH met AS (
  SELECT id_region, id_date, avg(temperature) AS t_moy, max(temperature) AS t_max,
         avg(humidite) AS humidite_moy, sum(precipitations_mm) AS pluie_mm
  FROM dw.dim_meteo GROUP BY id_region, id_date
)
SELECT d.date_complete, d.annee_mois, d.saison, d.jour_ouvre, c.nom_region, c.segment,
       round(m.t_moy, 1) AS temperature_moy, round(m.t_max, 1) AS temperature_max,
       round(m.humidite_moy, 0) AS humidite_moy, round(m.pluie_mm, 1) AS pluie_mm,
       count(*) AS nb_clients, sum(j.kwh) AS kwh, sum(j.kwh) / count(*) AS kwh_par_client
FROM mart.mv_conso_jour_client j
JOIN mart.v_client c USING (id_client_sk)
JOIN dw.dim_date d USING (id_date)
JOIN met m ON m.id_region = c.id_region AND m.id_date = j.id_date
GROUP BY d.date_complete, d.annee_mois, d.saison, d.jour_ouvre, c.nom_region, c.segment,
         m.t_moy, m.t_max, m.humidite_moy, m.pluie_mm;

-- ---------------------------------------------------------------------
-- MV 6 (datamart Contrôle des pertes) : chutes hebdomadaires > 70 %
-- par rapport à la moyenne glissante des 4 semaines précédentes
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW mart.mv_suspects_hebdo AS
WITH hebdo AS (
  SELECT j.id_client_sk, d.debut_semaine, sum(j.kwh) AS kwh_sem, count(DISTINCT j.id_date) AS nb_jours
  FROM mart.mv_conso_jour_client j JOIN dw.dim_date d USING (id_date)
  GROUP BY j.id_client_sk, d.debut_semaine
), glissant AS (
  SELECT h.*,
         avg(kwh_sem) OVER w AS moy_4s,
         count(*)     OVER w AS nb_sem_hist
  FROM hebdo h
  WHERE nb_jours = 7                                   -- semaines complètes uniquement
  WINDOW w AS (PARTITION BY id_client_sk ORDER BY debut_semaine
               ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING)
)
SELECT g.id_client_sk, c.id_client, c.id_compteur, c.nom_client, c.segment, c.code_zone,
       c.quartier, c.commune, c.nom_region, g.debut_semaine,
       extract(year FROM g.debut_semaine)::int AS annee,
       extract(month FROM g.debut_semaine)::int AS mois,
       round(g.kwh_sem, 1) AS kwh_semaine, round(g.moy_4s, 1) AS moyenne_4_semaines,
       round((1 - g.kwh_sem / nullif(g.moy_4s, 0)) * 100, 1) AS baisse_pct,
       CASE
         WHEN EXISTS (SELECT 1 FROM dw.dim_compteur v WHERE v.id_compteur = c.id_compteur
                        AND v.statut = 'suspendu' AND v.date_debut <= g.debut_semaine + 6
                        AND v.date_fin >= g.debut_semaine) THEN 'Suspension (expliquée)'
         WHEN EXISTS (SELECT 1 FROM dw.dim_compteur v WHERE v.id_compteur = c.id_compteur
                        AND v.statut = 'en_panne' AND v.date_debut <= g.debut_semaine + 6
                        AND v.date_fin >= g.debut_semaine) THEN 'Panne compteur déclarée'
         ELSE 'Fraude probable / anomalie non expliquée'
       END AS categorie
FROM glissant g
JOIN mart.v_client c USING (id_client_sk)
WHERE g.nb_sem_hist >= 2
  AND g.kwh_sem < 0.3 * g.moy_4s;

-- ---------------------------------------------------------------------
-- Vues métier (modèle sémantique)
-- ---------------------------------------------------------------------
-- Compteurs suspects : une ligne par compteur (première détection)
CREATE VIEW mart.v_compteurs_suspects AS
SELECT DISTINCT ON (id_compteur)
       id_compteur, id_client, nom_client, segment, code_zone, quartier, commune, nom_region,
       debut_semaine AS premiere_detection, kwh_semaine, moyenne_4_semaines, baisse_pct, categorie,
       CASE categorie WHEN 'Fraude probable / anomalie non expliquée' THEN 1
                      WHEN 'Panne compteur déclarée' THEN 2 ELSE 3 END AS priorite,
       (SELECT count(*) FROM mart.mv_suspects_hebdo s2 WHERE s2.id_compteur = s.id_compteur) AS nb_semaines_alerte
FROM mart.mv_suspects_hebdo s
ORDER BY id_compteur, debut_semaine;

-- Incidents aplatis
CREATE VIEW mart.v_incidents AS
SELECT i.id_evenement, d.date_complete, d.annee_mois, d.mois, t.heure, t.tranche,
       r.nom_region, z.commune, z.quartier, z.code_zone, i.heure_debut, i.heure_fin,
       i.duree_minutes, i.nb_clients_impactes, i.minutes_clients, i.cause,
       m.categorie AS meteo, m.precipitations_mm
FROM dw.fait_incidents i
JOIN dw.dim_date d USING (id_date) JOIN dw.dim_temps t USING (id_temps)
JOIN dw.dim_zone z USING (id_zone) JOIN dw.dim_region r USING (id_region)
LEFT JOIN dw.dim_meteo m USING (id_meteo);

-- Courbe de charge (drill-through jusqu'à la demi-heure)
CREATE VIEW mart.v_courbe_charge AS
SELECT cp.id_compteur, d.date_complete, t.heure_debut, t.libelle, t.tranche,
       f.kwh, f.montant_estime, f.code_qualite, cp.statut AS statut_ce_jour,
       m.temperature, m.categorie AS meteo
FROM dw.fait_consommation f
JOIN dw.dim_compteur cp USING (sk_compteur)
JOIN dw.dim_date d USING (id_date)
JOIN dw.dim_temps t USING (id_temps)
LEFT JOIN dw.dim_meteo m USING (id_meteo);

-- KPI mensuels (avec N-1 issu de l'historique de facturation)
CREATE VIEW mart.v_kpi_mensuel AS
WITH nbc AS (SELECT count(*)::numeric AS n FROM dw.dim_client),
c AS (
  SELECT d.annee, d.mois, d.annee_mois, sum(j.kwh) AS kwh, sum(j.kwh_hc) AS kwh_hc,
         sum(j.kwh_pointe) AS kwh_pointe, sum(j.montant) AS ca,
         count(DISTINCT j.id_client_sk) AS nb_compteurs
  FROM mart.mv_conso_jour_client j JOIN dw.dim_date d USING (id_date)
  GROUP BY d.annee, d.mois, d.annee_mois
), n1 AS (
  SELECT d.annee, d.mois, sum(f.kwh_facture) AS kwh
  FROM dw.fait_facturation_mensuelle f JOIN dw.dim_date d USING (id_date)
  GROUP BY d.annee, d.mois
), inc AS (
  SELECT d.annee, d.mois, count(*) AS nb_coupures, sum(i.minutes_clients) AS mc,
         sum(i.nb_clients_impactes) AS ci
  FROM dw.fait_incidents i JOIN dw.dim_date d USING (id_date) GROUP BY d.annee, d.mois
), sus AS (
  SELECT annee, mois, count(DISTINCT id_compteur) AS nb
  FROM mart.mv_suspects_hebdo WHERE categorie <> 'Suspension (expliquée)'
  GROUP BY annee, mois
)
SELECT c.annee, c.mois, c.annee_mois,
       round(c.kwh / 1000, 2)                                   AS conso_mwh,
       round(n1.kwh / 1000, 2)                                  AS conso_n1_mwh,
       round((c.kwh - n1.kwh) / nullif(n1.kwh, 0) * 100, 2)     AS variation_n1_pct,
       round((c.kwh_pointe / 8) / nullif(c.kwh / 48, 0), 3)     AS facteur_pointe,
       round(c.kwh_hc / nullif(c.kwh, 0) * 100, 2)              AS part_hc_pct,
       round(c.ca / 1e6, 2)                                     AS ca_millions_fcfa,
       coalesce(inc.nb_coupures, 0)                             AS nb_coupures,
       round(coalesce(inc.mc, 0) / nbc.n, 1)                    AS saidi_min_client,
       round(coalesce(inc.ci, 0) / nbc.n, 3)                    AS saifi_coupures_client,
       round(coalesce(sus.nb, 0)::numeric / c.nb_compteurs * 100, 2) AS taux_suspects_pct
FROM c CROSS JOIN nbc
LEFT JOIN n1  ON n1.annee = c.annee - 1 AND n1.mois = c.mois
LEFT JOIN inc ON inc.annee = c.annee AND inc.mois = c.mois
LEFT JOIN sus ON sus.annee = c.annee AND sus.mois = c.mois;

-- KPI annuels
CREATE VIEW mart.v_kpi_annuel AS
WITH nbc AS (SELECT count(*)::numeric AS n FROM dw.dim_client),
c AS (SELECT d.annee, sum(j.kwh) kwh, sum(j.kwh_hc) kwh_hc, sum(j.kwh_pointe) kwh_pointe,
             sum(j.montant) ca, count(DISTINCT j.id_client_sk) nb_compteurs
      FROM mart.mv_conso_jour_client j JOIN dw.dim_date d USING (id_date) GROUP BY d.annee),
n1 AS (SELECT d.annee, sum(kwh_facture) kwh FROM dw.fait_facturation_mensuelle f
       JOIN dw.dim_date d USING (id_date) GROUP BY d.annee),
inc AS (SELECT d.annee, sum(minutes_clients) mc, sum(nb_clients_impactes) ci, count(*) nb
        FROM dw.fait_incidents i JOIN dw.dim_date d USING (id_date) GROUP BY d.annee),
sus AS (SELECT annee, count(DISTINCT id_compteur) nb FROM mart.mv_suspects_hebdo
        WHERE categorie <> 'Suspension (expliquée)' GROUP BY annee)
SELECT c.annee,
       round(c.kwh / 1000, 1)                                AS conso_mwh,
       round(n1.kwh / 1000, 1)                               AS conso_n1_mwh,
       round((c.kwh - n1.kwh) / n1.kwh * 100, 2)             AS variation_n1_pct,
       round((c.kwh_pointe / 8) / (c.kwh / 48), 3)           AS facteur_pointe,
       round(c.kwh_hc / c.kwh * 100, 2)                      AS part_hc_pct,
       round(inc.mc / nbc.n, 1)                              AS saidi_min_client,
       round(inc.ci / nbc.n, 2)                              AS saifi_coupures_client,
       round(coalesce(sus.nb, 0)::numeric / c.nb_compteurs * 100, 2) AS taux_suspects_pct,
       round(c.ca / 1e6, 1)                                  AS ca_millions_fcfa
FROM c CROSS JOIN nbc
LEFT JOIN n1 ON n1.annee = c.annee - 1
LEFT JOIN inc ON inc.annee = c.annee
LEFT JOIN sus ON sus.annee = c.annee;

-- Fiches KPI : objectifs et seuils d'alerte (vert / orange / rouge)
CREATE TABLE IF NOT EXISTS mart.kpi_objectifs (
  code_kpi      varchar(30) PRIMARY KEY,
  libelle       varchar(60) NOT NULL,
  unite         varchar(20),
  sens          varchar(10) NOT NULL CHECK (sens IN ('hausse','baisse')),  -- "plus c'est haut, mieux c'est" ?
  objectif      numeric NOT NULL,
  seuil_orange  numeric NOT NULL,     -- au-delà (dans le mauvais sens) de l'objectif : orange
  seuil_rouge   numeric NOT NULL,     -- au-delà : rouge
  frequence     varchar(20),
  proprietaire  varchar(40)
);
