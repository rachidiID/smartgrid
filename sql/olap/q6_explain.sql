-- Q6 - Gain de performance : requête 1 (ROLLUP) sans puis avec vue matérialisée
\timing on
-- (a) SANS vue matérialisée : agrégation des 8,7 M lignes du fait + 4 jointures du flocon
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, SUMMARY ON)
SELECT r.nom_region, z.quartier, d.annee_mois, sum(f.kwh) AS kwh
FROM dw.fait_consommation f
JOIN dw.dim_date d USING (id_date) JOIN dw.dim_client c USING (id_client_sk)
JOIN dw.dim_zone z USING (id_zone) JOIN dw.dim_region r USING (id_region)
GROUP BY ROLLUP (r.nom_region, z.quartier, d.annee_mois);

-- (b) AVEC la vue matérialisée mart.mv_conso_mensuelle_zone (912 lignes pré-agrégées)
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, SUMMARY ON)
SELECT nom_region, quartier, annee_mois, sum(kwh) AS kwh
FROM mart.mv_conso_mensuelle_zone
GROUP BY ROLLUP (nom_region, quartier, annee_mois);

-- (c) Élagage de partitions : un seul mois -> une seule partition lue
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
SELECT sum(kwh) FROM dw.fait_consommation WHERE id_date BETWEEN 20250301 AND 20250331;

-- (d) Index (sk_compteur, id_date) : courbe de charge d'un compteur sur un jour (drill-through)
EXPLAIN (ANALYZE, COSTS OFF, SUMMARY ON)
SELECT id_temps, kwh FROM dw.fait_consommation WHERE sk_compteur = 1 AND id_date = 20250617;
