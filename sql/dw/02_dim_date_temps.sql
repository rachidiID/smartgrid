-- =====================================================================
-- Génération des dimensions Dim_Date (2024-2026) et Dim_Temps (48 lignes)
-- Script idempotent (ON CONFLICT DO NOTHING).
-- =====================================================================
SET search_path = dw;

-- Jours fériés du Bénin (fêtes musulmanes : dates approximatives, dépendent de la lune)
BEGIN;
CREATE TEMP TABLE IF NOT EXISTS feries_tmp (jf date PRIMARY KEY, nom text);
INSERT INTO feries_tmp VALUES
 ('2024-01-01','Jour de l''an'), ('2024-01-10','Fête du Vodoun'), ('2024-04-01','Lundi de Pâques'),
 ('2024-04-10','Ramadan (Aïd el-Fitr)'), ('2024-05-01','Fête du Travail'), ('2024-05-09','Ascension'),
 ('2024-05-20','Lundi de Pentecôte'), ('2024-06-16','Tabaski (Aïd el-Kébir)'),
 ('2024-08-01','Fête de l''Indépendance'), ('2024-08-15','Assomption'), ('2024-09-15','Maouloud'),
 ('2024-11-01','Toussaint'), ('2024-12-25','Noël'),
 ('2025-01-01','Jour de l''an'), ('2025-01-10','Fête du Vodoun'), ('2025-03-31','Ramadan (Aïd el-Fitr)'),
 ('2025-04-21','Lundi de Pâques'), ('2025-05-01','Fête du Travail'), ('2025-05-29','Ascension'),
 ('2025-06-06','Tabaski (Aïd el-Kébir)'), ('2025-06-09','Lundi de Pentecôte'),
 ('2025-08-01','Fête de l''Indépendance'), ('2025-08-15','Assomption'), ('2025-09-04','Maouloud'),
 ('2025-11-01','Toussaint'), ('2025-12-25','Noël'),
 ('2026-01-01','Jour de l''an'), ('2026-01-10','Fête du Vodoun'), ('2026-03-20','Ramadan (Aïd el-Fitr)'),
 ('2026-04-06','Lundi de Pâques'), ('2026-05-01','Fête du Travail'), ('2026-05-14','Ascension'),
 ('2026-05-25','Lundi de Pentecôte'), ('2026-05-27','Tabaski (Aïd el-Kébir)'),
 ('2026-08-01','Fête de l''Indépendance'), ('2026-08-15','Assomption'), ('2026-08-25','Maouloud'),
 ('2026-11-01','Toussaint'), ('2026-12-25','Noël')
ON CONFLICT DO NOTHING;

INSERT INTO dim_date
SELECT to_char(d, 'YYYYMMDD')::int,
       d,
       extract(day FROM d),
       extract(isodow FROM d),
       (ARRAY['lundi','mardi','mercredi','jeudi','vendredi','samedi','dimanche'])[extract(isodow FROM d)],
       extract(week FROM d),
       extract(isoyear FROM d),
       date_trunc('week', d)::date,
       extract(month FROM d),
       (ARRAY['janvier','février','mars','avril','mai','juin','juillet','août',
              'septembre','octobre','novembre','décembre'])[extract(month FROM d)],
       to_char(d, 'YYYY-MM'),
       extract(quarter FROM d),
       to_char(d, 'YYYY') || '-T' || extract(quarter FROM d),
       CASE WHEN extract(month FROM d) <= 6 THEN 1 ELSE 2 END,
       extract(year FROM d),
       extract(isodow FROM d) < 6 AND f.jf IS NULL,
       f.jf IS NOT NULL,
       f.nom,
       CASE WHEN extract(month FROM d) IN (12,1,2,3) THEN 'Grande saison sèche'
            WHEN extract(month FROM d) IN (4,5,6,7)  THEN 'Grande saison des pluies'
            WHEN extract(month FROM d) = 8           THEN 'Petite saison sèche'
            ELSE 'Petite saison des pluies' END
FROM generate_series(DATE '2024-01-01', DATE '2026-12-31', INTERVAL '1 day') AS g(d)
LEFT JOIN feries_tmp f ON f.jf = g.d::date
ON CONFLICT (id_date) DO NOTHING;

INSERT INTO dim_temps
SELECT s,
       make_time(s / 2, (s % 2) * 30, 0),
       make_time(((s + 1) / 2) % 24, ((s + 1) % 2) * 30, 0),
       s / 2,
       (s % 2) * 30,
       to_char(make_time(s / 2, (s % 2) * 30, 0), 'HH24:MI') || '-' ||
       to_char(make_time(((s + 1) / 2) % 24, ((s + 1) % 2) * 30, 0), 'HH24:MI'),
       CASE WHEN s / 2 < 6  THEN 'Nuit'
            WHEN s / 2 < 12 THEN 'Matin'
            WHEN s / 2 < 18 THEN 'Après-midi'
            WHEN s / 2 < 22 THEN 'Pointe soir'
            ELSE 'Soirée' END,
       CASE WHEN s / 2 < 6 THEN 1 WHEN s / 2 < 12 THEN 2 WHEN s / 2 < 18 THEN 3
            WHEN s / 2 < 22 THEN 4 ELSE 5 END,
       s / 2 BETWEEN 6 AND 21,           -- heures pleines : 06:00 - 21:59
       s / 2 BETWEEN 18 AND 21           -- pointe du soir : 18:00 - 21:59
FROM generate_series(0, 47) AS s
ON CONFLICT (id_temps) DO NOTHING;
COMMIT;
