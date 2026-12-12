-- Q2 - Croisement segment de clientèle x tranche horaire (CUBE) : où et quand se situe la pointe ?
-- part_pct : part de la consommation totale ; intensite : kWh moyen par compteur et par demi-heure
-- (les tranches n'ont pas la même durée : Pointe soir = 4 h, Soirée = 2 h, autres = 6 h).
SELECT coalesce(tc.segment, '* Tous segments') AS segment,
       coalesce(t.tranche, '* Toute la journée') AS tranche,
       round(sum(f.kwh) / 1000, 1) AS conso_mwh,
       round(sum(f.kwh) * 100.0 / max(sum(f.kwh)) OVER (), 1) AS part_total_pct,
       round(sum(f.kwh) * 100.0 / max(sum(f.kwh)) OVER (PARTITION BY GROUPING(tc.segment), tc.segment), 1) AS part_dans_segment_pct,
       round(sum(f.kwh) / count(*), 4) AS intensite_kwh_30min,
       GROUPING(tc.segment, t.tranche) AS niveau
FROM dw.fait_consommation f
JOIN dw.dim_temps t         USING (id_temps)
JOIN dw.dim_client c        USING (id_client_sk)
JOIN dw.dim_type_client tc  USING (id_type_client)
GROUP BY CUBE (tc.segment, t.tranche)
ORDER BY GROUPING(tc.segment), tc.segment, GROUPING(t.tranche), min(t.ordre_tranche);
