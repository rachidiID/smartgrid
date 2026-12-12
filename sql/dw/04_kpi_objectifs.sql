-- =====================================================================
-- Fiches KPI : objectifs cibles et seuils d'alerte (vert / orange / rouge)
-- sens = 'hausse' : plus c'est haut, mieux c'est   -> vert si valeur >= objectif,
--                   orange si valeur >= seuil_orange, rouge sinon
-- sens = 'baisse' : plus c'est bas, mieux c'est    -> vert si valeur <= objectif,
--                   orange si valeur <= seuil_orange, rouge sinon
-- Les cibles sont des hypothèses de gestion fixées avec la direction (budget 2025).
-- =====================================================================
TRUNCATE mart.kpi_objectifs;
INSERT INTO mart.kpi_objectifs VALUES
 ('conso_mwh',             'Consommation totale',          'MWh',              'hausse', 6000, 5800, 5800, 'Mensuelle',     'Direction commerciale'),
 ('variation_n1_pct',      'Variation N / N-1',            '%',                'hausse',    4,    2,    2, 'Mensuelle',     'Direction générale'),
 ('facteur_pointe',        'Facteur de pointe',            'ratio',            'baisse', 1.10, 1.25, 1.25, 'Mensuelle',     'Direction technique'),
 ('part_hc_pct',           'Part heures creuses',          '%',                'hausse',   25,   20,   20, 'Mensuelle',     'Direction commerciale'),
 ('saidi_min_client',      'SAIDI',                        'min / client / an', 'baisse',  600,  800,  800, 'Mensuelle',     'Direction technique'),
 ('saifi_coupures_client', 'SAIFI',                        'coupures / client', 'baisse',    8,   12,   12, 'Mensuelle',     'Direction technique'),
 ('taux_suspects_pct',     'Taux de compteurs suspects',   '%',                'baisse',    2,    4,    4, 'Hebdomadaire',  'Contrôle des pertes'),
 ('ca_millions_fcfa',      'Chiffre d''affaires estimé',   'M FCFA',           'hausse',  680,  650,  650, 'Mensuelle',     'Direction financière');

CREATE OR REPLACE VIEW mart.v_kpi_tableau AS
WITH v AS (
  SELECT a.annee, x.code_kpi, x.valeur
  FROM mart.v_kpi_annuel a
  CROSS JOIN LATERAL (VALUES
    ('conso_mwh', a.conso_mwh), ('variation_n1_pct', a.variation_n1_pct),
    ('facteur_pointe', a.facteur_pointe), ('part_hc_pct', a.part_hc_pct),
    ('saidi_min_client', a.saidi_min_client), ('saifi_coupures_client', a.saifi_coupures_client),
    ('taux_suspects_pct', a.taux_suspects_pct), ('ca_millions_fcfa', a.ca_millions_fcfa)
  ) AS x(code_kpi, valeur)
)
SELECT v.annee, o.libelle, v.valeur, o.unite, o.objectif, o.sens,
       CASE
         WHEN o.sens = 'hausse' AND v.valeur >= o.objectif     THEN 'Vert'
         WHEN o.sens = 'hausse' AND v.valeur >= o.seuil_orange THEN 'Orange'
         WHEN o.sens = 'baisse' AND v.valeur <= o.objectif     THEN 'Vert'
         WHEN o.sens = 'baisse' AND v.valeur <= o.seuil_orange THEN 'Orange'
         ELSE 'Rouge' END AS statut,
       round(CASE WHEN o.sens = 'hausse' THEN v.valeur / o.objectif * 100
                  ELSE o.objectif / nullif(v.valeur, 0) * 100 END, 1) AS atteinte_pct,
       o.frequence, o.proprietaire, v.code_kpi
FROM v JOIN mart.kpi_objectifs o USING (code_kpi);

-- Facteur de pointe et profil par segment (le KPI global est masqué par l'industrie)
CREATE OR REPLACE VIEW mart.v_pointe_segment AS
SELECT segment,
       round(sum(kwh_total) FILTER (WHERE tranche = 'Pointe soir') / sum(kwh_total) * 100, 1) AS part_pointe_soir_pct,
       round((sum(kwh_total) FILTER (WHERE tranche = 'Pointe soir') / sum(nb_mesures) FILTER (WHERE tranche = 'Pointe soir'))
             / (sum(kwh_total) / sum(nb_mesures)), 2) AS facteur_pointe,
       round(sum(kwh_total) FILTER (WHERE NOT est_heure_pleine) / sum(kwh_total) * 100, 1) AS part_hc_pct,
       round(sum(kwh_total) / 1000, 1) AS conso_mwh
FROM mart.mv_profil_horaire
GROUP BY segment;
