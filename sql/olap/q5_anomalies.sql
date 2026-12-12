-- Q5 - Détection d'anomalies : compteurs dont la consommation hebdomadaire chute de plus
-- de 70 % par rapport à leur moyenne glissante des 4 semaines précédentes
-- (AVG() OVER ROWS BETWEEN). Squelette du sujet, complété :
--   * semaines complètes uniquement (la 1re et la dernière semaine de l'année sont partielles)
--   * au moins 2 semaines d'historique
--   * qualification par le statut SCD2 du compteur (suspension = chute expliquée)
WITH hebdo AS (
  SELECT f.sk_compteur, cp.id_compteur, d.debut_semaine,
         sum(f.kwh) AS kwh_sem, count(DISTINCT f.id_date) AS nb_jours
  FROM dw.fait_consommation f
  JOIN dw.dim_date d USING (id_date)
  JOIN dw.dim_compteur cp USING (sk_compteur)
  GROUP BY f.sk_compteur, cp.id_compteur, d.debut_semaine
), par_compteur AS (                              -- une version SCD2 peut couper une semaine
  SELECT id_compteur, debut_semaine, sum(kwh_sem) AS kwh_sem, sum(nb_jours) AS nb_jours
  FROM hebdo GROUP BY id_compteur, debut_semaine
), glissant AS (
  SELECT *, avg(kwh_sem) OVER w AS moy_4s, count(*) OVER w AS nb_hist
  FROM par_compteur WHERE nb_jours = 7
  WINDOW w AS (PARTITION BY id_compteur ORDER BY debut_semaine
               ROWS BETWEEN 4 PRECEDING AND 1 PRECEDING)
)
SELECT g.id_compteur, g.debut_semaine, round(g.kwh_sem, 1) AS kwh_semaine,
       round(g.moy_4s, 1) AS moyenne_4s, round((1 - g.kwh_sem / g.moy_4s) * 100, 1) AS baisse_pct,
       (SELECT string_agg(DISTINCT v.statut, ',') FROM dw.dim_compteur v
         WHERE v.id_compteur = g.id_compteur AND v.date_debut <= g.debut_semaine + 6
           AND v.date_fin >= g.debut_semaine) AS statut_semaine
FROM glissant g
WHERE g.nb_hist >= 2 AND g.kwh_sem < 0.3 * g.moy_4s
ORDER BY g.id_compteur, g.debut_semaine;
