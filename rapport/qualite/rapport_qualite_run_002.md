# Rapport qualité ETL - exécution n°2

- **Généré le** : 12/12/2026 21:54:00
- **Fenêtre traitée** : 2025-07-01 → 2025-12-31 (chargement incrémental)
- **Durée** : 253.1 s

## Synthèse des contrôles

| Contrôle | Valeur | Seuil | Résultat | Détail |
|---|---:|---|---|---|
| 01_volume_source_vs_staging | 0 | = 0 | 🟢 OK | Cassandra 4,390,266 / staging 4,390,266 |
| 02_completude_cible | 1.0 | >= 0,999 | 🟢 OK | 4,416,000 lignes chargées / 4,416,000 demi-heures attendues |
| 03_checksum_kwh_mesures | 0.0 | <= 0,01 % | 🟢 OK | source valide 2,966,667.5 kWh / cible (M) 2,966,667.5 kWh |
| 04_taux_manquants | 0.005827 | <= 2 % | 🟢 OK | 25,734 manquantes, 25,734 interpolées, 0 non récupérables |
| 05_taux_aberrantes | 0.000193 | <= 0,1 % | 🟢 OK | 269 négatives, 577 pics (> 10 x P95) |
| 06_impact_corrections_kwh | 0.001226 | info | 🟢 OK | brut 2,988,440.0 kWh -> cible 2,984,776.2 kWh |
| 07_integrite_referentielle | 0 | = 0 | 🟢 OK | clés étrangères orphelines dans fait_consommation |
| 08_coherence_scd2 | 0 | = 0 | 🟢 OK | faits rattachés à une version de compteur non valide à leur date |
| 09_couverture_meteo | 1.0 | = 1 | 🟢 OK | part des mesures rattachées à une observation météo |
| 10_incidents_source_vs_cible | 0 | = 0 | 🟢 OK | 219 coupures lues / 219 chargées |

**Bilan** : 10/10 contrôles sans anomalie bloquante.

## Volumes par mois

| Mois | Source Cassandra | Attendu | Chargé | Manquantes | Interpolées | Aberrantes | kWh chargés |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025-07 | 739,700 | 744,000 | 744,000 | 4,300 | 4,300 | 140 | 483,989 |
| 2025-08 | 739,596 | 744,000 | 744,000 | 4,404 | 4,404 | 132 | 489,584 |
| 2025-09 | 715,812 | 720,000 | 720,000 | 4,188 | 4,188 | 146 | 471,305 |
| 2025-10 | 739,630 | 744,000 | 744,000 | 4,370 | 4,370 | 146 | 511,318 |
| 2025-11 | 715,842 | 720,000 | 720,000 | 4,158 | 4,158 | 131 | 510,194 |
| 2025-12 | 739,686 | 744,000 | 744,000 | 4,314 | 4,314 | 151 | 518,386 |

## Dimensions

- compteurs_nouveaux : 0
- compteurs_versions : 28
- tarifs_versions : 4
- meteo_lignes : 17664
- facturation_2024_lignes : 0

## Règles appliquées

- Mesure manquante : demi-heure absente de Cassandra pour un compteur connu.
- Aberrante : kWh négatif, ou pic > 10 × P95 mensuel du compteur et > 1.0 kWh.
- Interpolation linéaire sur la série du compteur, trous de 12 demi-heures (6 h) maximum.
- Les zéros pendant une coupure sont des mesures valides (tension nulle) et ne sont pas interpolés.
- code_qualite : M = mesurée, I = interpolée, C = aberrante corrigée.