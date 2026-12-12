-- =====================================================================
-- Requêtes Q1 à Q4 (chacune lit UNE seule partition)
-- Exécution : docker exec -i sg-cassandra cqlsh < cassandra/03_requetes.cql
-- =====================================================================
USE smartgrid;
TRACING OFF;

-- Q1 : courbe de charge du compteur CPT00001 le 17 juin 2025 (48 points)
SELECT horodatage, kwh, tension FROM mesures_par_compteur_jour
WHERE id_compteur = 'CPT00001' AND jour = '2025-06-17';

-- Q1 bis : restriction sur la clé de clustering (pointe du soir 18h-22h)
SELECT horodatage, kwh FROM mesures_par_compteur_jour
WHERE id_compteur = 'CPT00001' AND jour = '2025-06-17'
  AND horodatage >= '2025-06-17 18:00:00+0000' AND horodatage < '2025-06-17 22:00:00+0000';

-- Q2 : compteurs de la zone Akpakpa (Cotonou) avec leur type de client
SELECT type_client, id_compteur, nom_client, modele, statut, puissance_kva
FROM compteurs_par_zone WHERE code_zone = 'COT-AKP';

-- Q2 bis : uniquement les commerces de la zone (préfixe de la clé de clustering)
SELECT id_compteur, nom_client FROM compteurs_par_zone
WHERE code_zone = 'COT-AKP' AND type_client = 'COM';

-- Q3 : coupures du 28 juin 2025 dans l'Atlantique, triées par heure
SELECT heure_debut, heure_fin, quartier, duree_minutes, nb_clients_impactes, cause
FROM coupures_par_region_jour WHERE code_region = 'ATL' AND jour = '2025-06-28';

-- Q3 bis : même question pour le Littoral
SELECT heure_debut, quartier, duree_minutes, nb_clients_impactes, cause
FROM coupures_par_region_jour WHERE code_region = 'LIT' AND jour = '2025-06-28';

-- Q4 : consommation journalière du client CLI00001 en mars 2025
SELECT jour, kwh_total, kwh_hp, kwh_hc, nb_mesures FROM conso_journaliere_client
WHERE id_client = 'CLI00001' AND mois = '2025-03';

-- Contre-exemple : requête NON supportée par le modèle (pas de clé de partition)
-- Cassandra la refuse sans ALLOW FILTERING, car elle imposerait un parcours complet
-- du cluster ; c'est la justification d'un entrepôt relationnel pour l'analytique.
SELECT * FROM mesures_par_compteur_jour WHERE kwh > 50 LIMIT 5;
