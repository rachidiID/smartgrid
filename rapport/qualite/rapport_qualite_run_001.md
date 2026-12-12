# Rapport qualité ETL - exécution n°1

- **Généré le** : 12/12/2026 21:48:14
- **Fenêtre traitée** : 2025-01-01 → 2025-06-30 (chargement incrémental)
- **Durée** : 385.9 s

## Synthèse des contrôles

| Contrôle | Valeur | Seuil | Résultat | Détail |
|---|---:|---|---|---|
| 01_volume_source_vs_staging | 0 | = 0 | 🟢 OK | Cassandra 4,318,412 / staging 4,318,412 |
| 02_completude_cible | 1.0 | >= 0,999 | 🟢 OK | 4,344,000 lignes chargées / 4,344,000 demi-heures attendues |
| 03_checksum_kwh_mesures | 0.0 | <= 0,01 % | 🟢 OK | source valide 3,111,463.0 kWh / cible (M) 3,111,463.0 kWh |
| 04_taux_manquants | 0.00589 | <= 2 % | 🟢 OK | 25,588 manquantes, 25,588 interpolées, 0 non récupérables |
| 05_taux_aberrantes | 0.000188 | <= 0,1 % | 🟢 OK | 271 négatives, 540 pics (> 10 x P95) |
| 06_impact_corrections_kwh | 0.002407 | info | 🟢 OK | brut 3,137,837.2 kWh -> cible 3,130,283.4 kWh |
| 07_integrite_referentielle | 0 | = 0 | 🟢 OK | clés étrangères orphelines dans fait_consommation |
| 08_coherence_scd2 | 0 | = 0 | 🟢 OK | faits rattachés à une version de compteur non valide à leur date |
| 09_couverture_meteo | 1.0 | = 1 | 🟢 OK | part des mesures rattachées à une observation météo |
| 10_incidents_source_vs_cible | 0 | = 0 | 🟢 OK | 236 coupures lues / 236 chargées |

**Bilan** : 10/10 contrôles sans anomalie bloquante.

## Volumes par mois

| Mois | Source Cassandra | Attendu | Chargé | Manquantes | Interpolées | Aberrantes | kWh chargés |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-01 | 739,751 | 744,000 | 744,000 | 4,249 | 4,249 | 148 | 528,072 |
| 2025-02 | 667,865 | 672,000 | 672,000 | 4,135 | 4,135 | 128 | 499,860 |
| 2025-03 | 739,761 | 744,000 | 744,000 | 4,239 | 4,239 | 134 | 551,123 |
| 2025-04 | 715,681 | 720,000 | 720,000 | 4,319 | 4,319 | 131 | 531,176 |
| 2025-05 | 739,652 | 744,000 | 744,000 | 4,348 | 4,348 | 125 | 535,949 |
| 2025-06 | 715,702 | 720,000 | 720,000 | 4,298 | 4,298 | 145 | 484,103 |

## Dimensions

- compteurs_nouveaux : 500
- compteurs_versions : 46
- tarifs_versions : 4
- meteo_lignes : 17376
- facturation_2024_lignes : 6000

## Règles appliquées

- Mesure manquante : demi-heure absente de Cassandra pour un compteur connu.
- Aberrante : kWh négatif, ou pic > 10 × P95 mensuel du compteur et > 1.0 kWh.
- Interpolation linéaire sur la série du compteur, trous de 12 demi-heures (6 h) maximum.
- Les zéros pendant une coupure sont des mesures valides (tension nulle) et ne sont pas interpolés.
- code_qualite : M = mesurée, I = interpolée, C = aberrante corrigée.