-- =====================================================================
-- Exemples d'insertion CQL (le chargement massif est fait par
-- cassandra/charger_cassandra.py avec des requêtes préparées).
-- Exécution : docker exec -i sg-cassandra cqlsh < cassandra/02_insertions.cql
-- =====================================================================
USE smartgrid;

-- Un compteur de démonstration dans la zone de Ganhi (Cotonou)
INSERT INTO compteurs_par_zone (code_zone, type_client, id_compteur, id_client, nom_client,
                                quartier, commune, code_region, modele, statut, puissance_kva)
VALUES ('COT-GAN', 'COM', 'CPTDEMO1', 'CLIDEMO1', 'Pharmacie de démonstration',
        'Ganhi', 'Cotonou', 'LIT', 'Hexing HXE310', 'actif', 12);

-- Trois mesures demi-horaires : la partition (CPTDEMO1, 2025-12-31) reçoit 3 lignes,
-- rangées automatiquement par horodatage (clé de clustering).
INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)
VALUES ('CPTDEMO1', '2025-12-31', '2025-12-31 08:30:00+0000', 1.2140, 229.4);
INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)
VALUES ('CPTDEMO1', '2025-12-31', '2025-12-31 08:00:00+0000', 0.9876, 230.1);
INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)
VALUES ('CPTDEMO1', '2025-12-31', '2025-12-31 09:00:00+0000', 1.3502, 228.7);

-- Upsert : réécrire la même clé primaire REMPLACE la valeur (pas de doublon)
INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)
VALUES ('CPTDEMO1', '2025-12-31', '2025-12-31 09:00:00+0000', 1.3600, 228.9);

-- Batch UNLOGGED mono-partition (atomique sur une seule partition, efficace)
BEGIN UNLOGGED BATCH
  INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)
  VALUES ('CPTDEMO1', '2025-12-31', '2025-12-31 09:30:00+0000', 1.4011, 229.0);
  INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)
  VALUES ('CPTDEMO1', '2025-12-31', '2025-12-31 10:00:00+0000', 1.5230, 229.2);
APPLY BATCH;

-- Coupure de démonstration
INSERT INTO coupures_par_region_jour (code_region, jour, heure_debut, id_evenement, code_zone,
       quartier, heure_fin, duree_minutes, nb_clients_impactes, cause)
VALUES ('LIT', '2025-12-31', '2025-12-31 19:10:00+0000', 'EVTDEMO1', 'COT-GAN', 'Ganhi',
        '2025-12-31 19:55:00+0000', 45, 1, 'Démonstration');

-- Agrégat journalier client
INSERT INTO conso_journaliere_client (id_client, mois, jour, id_compteur, kwh_total, kwh_hp, kwh_hc, nb_mesures)
VALUES ('CLIDEMO1', '2025-12', '2025-12-31', 'CPTDEMO1', 6.4359, 6.4359, 0, 5);

-- Donnée à durée de vie (TTL) : la ligne disparaît d'elle-même après 1 heure
INSERT INTO evenements_par_compteur (id_compteur, mois, horodatage, id_evenement, type_evenement, detail)
VALUES ('CPTDEMO1', '2025-12', '2025-12-31 10:00:00+0000', 'ALRDEMO1', 'ALERTE_SURCONSO', 'démo TTL')
USING TTL 3600;

SELECT id_compteur, horodatage, kwh FROM mesures_par_compteur_jour
WHERE id_compteur = 'CPTDEMO1' AND jour = '2025-12-31';
SELECT id_evenement, TTL(detail) AS ttl_restant_s FROM evenements_par_compteur
WHERE id_compteur = 'CPTDEMO1' AND mois = '2025-12';

-- Nettoyage des données de démonstration
DELETE FROM mesures_par_compteur_jour WHERE id_compteur = 'CPTDEMO1' AND jour = '2025-12-31';
DELETE FROM compteurs_par_zone WHERE code_zone = 'COT-GAN' AND type_client = 'COM' AND id_compteur = 'CPTDEMO1';
DELETE FROM coupures_par_region_jour WHERE code_region = 'LIT' AND jour = '2025-12-31'
  AND heure_debut = '2025-12-31 19:10:00+0000' AND id_evenement = 'EVTDEMO1';
DELETE FROM conso_journaliere_client WHERE id_client = 'CLIDEMO1' AND mois = '2025-12';
DELETE FROM evenements_par_compteur WHERE id_compteur = 'CPTDEMO1' AND mois = '2025-12';
