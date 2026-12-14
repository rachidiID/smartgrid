-- =====================================================================
-- Couche d'exposition Power BI (schéma "pbi")
-- ---------------------------------------------------------------------
-- Power BI ne lit que ces vues, jamais directement dw ou mart.
-- Justifications :
--   1. le connecteur PostgreSQL de Power BI ne propose pas toujours les
--      vues matérialisées : une vue simple par-dessus les rend visibles ;
--   2. un "numeric" sans précision peut provoquer un dépassement à
--      l'import : les montants et les kWh sont convertis en float8 ;
--   3. Power BI n'accepte pas de hiérarchie répartie sur deux tables :
--      le nom de la région et le segment sont recopiés dans la zone et le
--      client (dénormalisation limitée à la couche de restitution) ;
--   4. l'entrepôt peut évoluer sans casser le modèle : les vues font contrat.
-- Script relançable : le schéma est recréé à chaque exécution.
-- =====================================================================
DROP SCHEMA IF EXISTS pbi CASCADE;
CREATE SCHEMA pbi;

-- ---------------- Dimensions ----------------------------------------
-- Calendrier complet (2024 à 2026), nécessaire à la comparaison N / N-1
CREATE VIEW pbi.dim_date AS
SELECT id_date, date_complete, jour, nom_jour, semaine_iso, debut_semaine, mois, nom_mois,
       annee_mois::text AS annee_mois, trimestre, libelle_trimestre::text AS libelle_trimestre,
       semestre, annee, jour_ouvre, jour_ferie, saison,
       -- libellé court : les 12 mois tiennent sur un axe sans être inclinés
       (ARRAY['janv.','févr.','mars','avr.','mai','juin','juil.','août',
              'sept.','oct.','nov.','déc.'])[mois] AS mois_court
FROM dw.dim_date;

-- 48 demi-heures de la journée
CREATE VIEW pbi.dim_temps AS
SELECT id_temps, left(libelle, 5) AS heure_libelle,
       -- heure décimale (18,5 = 18 h 30) : permet un axe continu, sans barre de défilement
       (heure + substr(libelle, 4, 2)::int / 60.0)::float8 AS heure_decimale, heure, tranche, ordre_tranche,
       est_heure_pleine, est_pointe
FROM dw.dim_temps;

CREATE VIEW pbi.dim_region AS
SELECT id_region, nom_region, chef_lieu, climat
FROM dw.dim_region;

-- nom_region recopié : hiérarchie Région > Commune > Quartier
CREATE VIEW pbi.dim_zone AS
SELECT z.id_zone, z.code_zone, z.quartier, z.commune, z.id_region, r.nom_region,
       z.latitude::float8 AS latitude, z.longitude::float8 AS longitude
FROM dw.dim_zone z
JOIN dw.dim_region r USING (id_region);

CREATE VIEW pbi.dim_type_client AS
SELECT id_type_client, segment, niveau_tension
FROM dw.dim_type_client;

-- segment recopié : hiérarchie Segment > Client
CREATE VIEW pbi.dim_client AS
SELECT c.id_client_sk, c.id_client, c.nom_client, c.id_type_client, t.segment,
       c.id_zone, c.puissance_kva, c.code_tarif
FROM dw.dim_client c
JOIN dw.dim_type_client t USING (id_type_client);

CREATE VIEW pbi.dim_meteo AS
SELECT id_meteo, temperature::float8 AS temperature, precipitations_mm::float8 AS precipitations_mm,
       classe_temperature, categorie
FROM dw.dim_meteo;

-- ---------------- Faits et datamarts --------------------------------
-- Table de faits demandée par le sujet : une mesure par compteur et par demi-heure
-- (8 760 000 lignes, compressées en colonnes par le moteur VertiPaq)
CREATE VIEW pbi.fait_consommation AS
SELECT id_date, id_temps, id_client_sk, sk_compteur, sk_tarif,
       kwh::float8 AS kwh, montant_estime::float8 AS montant_estime
FROM dw.fait_consommation;

-- Dimensions à évolution lente (type 2) : tarifs et statuts des compteurs
CREATE VIEW pbi.dim_tarif AS
SELECT sk_tarif, code_tarif, libelle, prix_kwh_hp::float8 AS prix_kwh_hp,
       prix_kwh_hc::float8 AS prix_kwh_hc, date_debut, date_fin, est_courant
FROM dw.dim_tarif;

CREATE VIEW pbi.dim_compteur AS
SELECT sk_compteur, id_compteur, modele, statut, date_debut, date_fin, est_courant
FROM dw.dim_compteur;

-- Facturation 2024 de l'ancien système (référence N-1)
CREATE VIEW pbi.facturation AS
SELECT id_date, id_client_sk, kwh_facture::float8 AS kwh_facture
FROM dw.fait_facturation_mensuelle;

CREATE VIEW pbi.incidents AS
SELECT id_incident, id_date, id_temps, id_zone, id_meteo, duree_minutes,
       nb_clients_impactes, minutes_clients, cause
FROM dw.fait_incidents;

-- Profil de charge moyen par segment et par demi-heure
CREATE VIEW pbi.profil_horaire AS
SELECT segment, saison, type_jour, id_temps,
       kwh_total::float8 AS kwh_total, nb_mesures
FROM mart.mv_profil_horaire;

-- Effet de la météo : une ligne par jour, région et segment
CREATE VIEW pbi.meteo_conso AS
SELECT date_complete, nom_region, segment, temperature_moy::float8 AS temperature_moy,
       nb_clients, kwh::float8 AS kwh
FROM mart.mv_meteo_conso_jour;

CREATE VIEW pbi.kpi_objectifs AS
SELECT code_kpi, libelle, unite, sens, objectif::float8 AS objectif,
       seuil_orange::float8 AS seuil_orange, proprietaire,
       -- valeur calculée par l'entrepôt : sert à prouver que le DAX donne le même résultat
       (SELECT v.valeur::float8 FROM mart.v_kpi_tableau v WHERE v.code_kpi = o.code_kpi) AS valeur_sql,
       CASE code_kpi WHEN 'conso_mwh' THEN 1 WHEN 'ca_millions_fcfa' THEN 1 WHEN 'saidi_min_client' THEN 1
                     WHEN 'facteur_pointe' THEN 3 ELSE 2 END AS decimales,
       -- ordre d'affichage stable dans le tableau des KPI
       array_position(ARRAY['conso_mwh','variation_n1_pct','facteur_pointe','part_hc_pct',
                            'saidi_min_client','saifi_coupures_client','taux_suspects_pct',
                            'ca_millions_fcfa']::text[], code_kpi::text) AS ordre
FROM mart.kpi_objectifs o;

-- ---------------- Contrôle des pertes -------------------------------
-- Compteurs à contrôler : les suspensions (baisse expliquée) sont exclues
CREATE VIEW pbi.suspects AS
SELECT s.id_compteur, c.id_client_sk, s.nom_client, s.segment, s.quartier,
       s.premiere_detection, s.baisse_pct::float8 AS baisse_pct,
       s.nb_semaines_alerte,
       CASE s.priorite WHEN 1 THEN 'Fraude probable' ELSE 'Panne déclarée' END AS categorie,
       s.priorite
FROM mart.v_compteurs_suspects s
JOIN dw.dim_client c USING (id_client)
WHERE s.categorie <> 'Suspension (expliquée)';

-- Courbe de charge à la demi-heure des seuls compteurs suspects : permet le
-- drill-through jusqu'au grain le plus fin sans importer les 8,76 M de mesures
CREATE VIEW pbi.courbe_suspects AS
SELECT s.id_compteur, d.date_complete, d.debut_semaine, t.id_temps,
       left(t.libelle, 5) AS heure_libelle,
       (t.heure + substr(t.libelle, 4, 2)::int / 60.0)::float8 AS heure_decimale, f.kwh::float8 AS kwh,
       CASE
         WHEN d.date_complete >= s.premiere_detection - 28
          AND d.date_complete <  s.premiere_detection      THEN 'Avant la chute'
         WHEN d.date_complete >= s.premiere_detection
          AND d.date_complete <  s.premiere_detection + 21 THEN 'Pendant la chute'
         ELSE 'Reste de l''année'
       END AS periode,
       -- les semaines coupées par le 1er janvier ou le 31 décembre faussent la courbe
       (d.debut_semaine >= DATE '2025-01-01' AND d.debut_semaine + 6 <= DATE '2025-12-31') AS semaine_complete
FROM dw.fait_consommation f
JOIN dw.dim_compteur cp USING (sk_compteur)
JOIN pbi.suspects s     ON s.id_compteur = cp.id_compteur
JOIN dw.dim_date d      USING (id_date)
JOIN dw.dim_temps t     USING (id_temps);

-- Historique des statuts des compteurs suspects (dimension à évolution lente, type 2)
CREATE VIEW pbi.historique_compteur AS
SELECT c.id_compteur, c.statut, c.motif_changement, c.date_debut, c.date_fin, c.est_courant
FROM dw.dim_compteur c
JOIN pbi.suspects s ON s.id_compteur = c.id_compteur;
