-- Q4 - Les 5 zones les plus touchées par les coupures, par région (RANK() OVER PARTITION BY)
WITH par_zone AS (
  SELECT r.nom_region, z.quartier, z.commune,
         count(*)                      AS nb_coupures,
         sum(i.duree_minutes)          AS duree_totale_min,
         sum(i.minutes_clients)        AS minutes_clients,
         round(avg(i.duree_minutes))   AS duree_moy_min
  FROM dw.fait_incidents i
  JOIN dw.dim_zone z   USING (id_zone)
  JOIN dw.dim_region r USING (id_region)
  GROUP BY r.nom_region, z.quartier, z.commune
), classe AS (
  SELECT *, RANK() OVER (PARTITION BY nom_region ORDER BY nb_coupures DESC) AS rang,
            RANK() OVER (ORDER BY minutes_clients DESC) AS rang_national_impact
  FROM par_zone
)
SELECT nom_region, rang, quartier, nb_coupures, duree_totale_min, duree_moy_min,
       minutes_clients, rang_national_impact
FROM classe WHERE rang <= 5
ORDER BY nom_region, rang;
