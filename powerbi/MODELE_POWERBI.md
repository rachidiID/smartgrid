# Modèle Power BI - SmartGrid Analytics

> Ce document est la spécification de départ. Le modèle livré (`SmartGrid_Analytics.pbix`, `SmartGrid.pbip`) passe par les
> vues du schéma `pbi` et importe la table de faits complète : voir `generer_pbip.py`, `restaurer_entrepot.ps1` et
> `../sql/dw/05_powerbi.sql`, qui font foi.

## 1. Récupérer les données

1. Installer PostgreSQL 15 ou plus récent.
2. Créer une base vide puis restaurer la sauvegarde `smartgrid_dw.dump` (schémas `dw` et `mart`) :

   ```
   createdb -U postgres smartgrid_dw
   pg_restore -U postgres -d smartgrid_dw --no-owner smartgrid_dw.dump
   ```

   (La sauvegarde est produite par `pg_dump -U smartgrid -d smartgrid -n dw -n mart -Fc`.)
3. Dans Power BI Desktop : Obtenir les données, Base de données PostgreSQL, serveur `localhost`, base `smartgrid_dw`.

## 2. Tables à importer

| Mode | Tables |
|---|---|
| Importer | `dw.dim_date`, `dw.dim_temps`, `dw.dim_region`, `dw.dim_zone`, `dw.dim_type_client`, `dw.dim_client`, `dw.dim_compteur`, `dw.dim_tarif`, `dw.dim_meteo`, `dw.fait_incidents`, `dw.fait_facturation_mensuelle` |
| Importer | `mart.mv_conso_jour_client` (8,76 M lignes agrégées en 182 500 : à utiliser à la place de `fait_consommation`), `mart.mv_profil_horaire`, `mart.mv_qualite_service_zone`, `mart.mv_suspects_hebdo`, `mart.kpi_objectifs` |
| Ne pas importer | `dw.fait_consommation` (8,76 M lignes) : trop lourd pour un import, les vues du schéma `mart` en sont l'agrégat |

## 3. Relations (plusieurs vers un, filtre unidirectionnel de la dimension vers le fait)

| Table | Dimension | Clé |
|---|---|---|
| `fait_incidents` | `dim_zone` | `id_zone` |
| `fait_incidents` | `dim_date` | `id_date` |
| `fait_incidents` | `dim_temps` | `id_temps` |
| `fait_incidents` | `dim_meteo` | `id_meteo` |
| `fait_facturation_mensuelle` | `dim_date` | `id_date` |
| `fait_facturation_mensuelle` | `dim_client` | `id_client_sk` |
| `mv_conso_jour_client` | `dim_date` | `id_date` |
| `mv_conso_jour_client` | `dim_client` | `id_client_sk` |
| `dim_client` | `dim_type_client` | `id_type_client` |
| `dim_client` | `dim_zone` | `id_zone` |
| `dim_zone` | `dim_region` | `id_region` |

Marquer `dim_date` comme table de dates (colonne `date_complete`).

## 4. Hiérarchies

- **Calendrier** (`dim_date`) : `annee` > `libelle_trimestre` > `nom_mois` > `jour`
- **Géographie** : `dim_region.nom_region` > `dim_zone.commune` > `dim_zone.quartier`
- **Clientèle** : `dim_type_client.segment` > `dim_client.nom_client`

## 5. Mesures DAX

```dax
Conso MWh = DIVIDE(SUM(mv_conso_jour_client[kwh]), 1000)

Conso N-1 =
CALCULATE(
    DIVIDE(SUM(fait_facturation_mensuelle[kwh_facture]), 1000),
    SAMEPERIODLASTYEAR(dim_date[date_complete])
)

Variation % = DIVIDE([Conso MWh] - [Conso N-1], [Conso N-1])

Part HC % =
DIVIDE(SUM(mv_conso_jour_client[kwh_hc]), SUM(mv_conso_jour_client[kwh]))

SAIDI =
DIVIDE(SUM(fait_incidents[minutes_clients]), DISTINCTCOUNT(dim_client[id_client]))
```

Remarques :

- La comparaison N / N-1 s'appuie sur la facturation 2024 de l'ancien système (`fait_facturation_mensuelle`) ;
  `Conso MWh` (compteurs intelligents, 2025) et `Conso N-1` n'ont pas la même source, d'où une comparabilité imparfaite
  (voir les limites du rapport).
- Équivalents SQL utilisés par Metabase : vues `mart.v_kpi_mensuel`, `mart.v_kpi_annuel` et `mart.v_kpi_tableau`.

## 6. Tableaux de bord à reproduire

Les trois vues (stratégique, tactique, opérationnelle) sont décrites dans le rapport, section 8, et leurs définitions
exactes figurent dans `metabase/export/` (JSON) : mêmes visuels, mêmes filtres (Région, Segment ; Zone et Compteur pour la
vue opérationnelle), mêmes titres formulés comme des messages, une couleur fixe par segment.

Le fichier `.pbix` produit sous Windows est à déposer dans ce dossier (`powerbi/SmartGrid.pbix`).
