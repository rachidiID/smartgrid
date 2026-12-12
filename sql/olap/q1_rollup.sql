-- Q1 - Consommation par région, zone et mois avec sous-totaux et total général (ROLLUP)
-- GROUPING() distingue les lignes de sous-total (1) des lignes de détail (0).
SELECT CASE WHEN GROUPING(r.nom_region) = 1 THEN '== TOTAL GÉNÉRAL ==' ELSE r.nom_region END AS region,
       CASE WHEN GROUPING(r.nom_region) = 1 THEN ''
            WHEN GROUPING(z.quartier) = 1 THEN '-- sous-total région'
            ELSE z.quartier END AS zone,
       CASE WHEN GROUPING(z.quartier) = 1 THEN ''
            WHEN GROUPING(d.annee_mois) = 1 THEN '-- sous-total zone'
            ELSE d.annee_mois END AS mois,
       round(sum(f.kwh) / 1000, 2) AS conso_mwh,
       round(sum(f.montant_estime) / 1e6, 2) AS ca_mfcfa,
       GROUPING(r.nom_region, z.quartier, d.annee_mois) AS niveau
FROM dw.fait_consommation f
JOIN dw.dim_date d    USING (id_date)
JOIN dw.dim_client c  USING (id_client_sk)
JOIN dw.dim_zone z    USING (id_zone)
JOIN dw.dim_region r  USING (id_region)
GROUP BY ROLLUP (r.nom_region, z.quartier, d.annee_mois)
ORDER BY GROUPING(r.nom_region), r.nom_region, GROUPING(z.quartier), z.quartier,
         GROUPING(d.annee_mois), d.annee_mois;
