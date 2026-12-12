-- Q3 - Corrélation température / consommation par segment (CORR)
-- (a) grain demi-horaire : biaisée par le cycle journalier (la chaleur culmine à 14 h,
--     la consommation des ménages à 20 h) -> corrélation trompeuse.
SELECT tc.segment,
       round(corr(m.temperature, f.kwh)::numeric, 3) AS corr_demi_horaire,
       count(*) AS nb_points
FROM dw.fait_consommation f
JOIN dw.dim_meteo m         USING (id_meteo)
JOIN dw.dim_client c        USING (id_client_sk)
JOIN dw.dim_type_client tc  USING (id_type_client)
GROUP BY tc.segment ORDER BY tc.segment;

-- (b) grain journalier (température moyenne du jour vs kWh moyen par client) :
--     neutralise le cycle jour/nuit ; REGR_SLOPE = kWh supplémentaires par °C et par client.
SELECT segment,
       round(corr(temperature_moy, kwh_par_client)::numeric, 3)        AS corr_journaliere,
       round(regr_slope(kwh_par_client, temperature_moy)::numeric, 3)  AS kwh_par_degre_client,
       round(regr_r2(kwh_par_client, temperature_moy)::numeric, 3)     AS r2,
       count(*) AS nb_jours_region
FROM mart.mv_meteo_conso_jour
GROUP BY segment ORDER BY corr_journaliere DESC;

-- (c) même calcul, jours ouvrés uniquement, par région (effet climatique local)
SELECT nom_region, segment, round(corr(temperature_moy, kwh_par_client)::numeric, 3) AS corr_jours_ouvres
FROM mart.mv_meteo_conso_jour WHERE jour_ouvre
GROUP BY nom_region, segment ORDER BY nom_region, segment;
