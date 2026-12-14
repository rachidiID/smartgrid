#!/usr/bin/env python3
"""
SmartGrid Analytics - Génération du projet Power BI (format PBIP)
=================================================================
Produit powerbi/SmartGrid.pbip : modèle sémantique (TMDL) et rapport (PBIR).

Pourquoi générer au lieu de cliquer à la main ?
  * reproductible : le même script redonne exactement le même rapport ;
  * versionnable : TMDL et PBIR sont des fichiers texte, lisibles dans git ;
  * justifiable : chaque relation, mesure et visuel est écrit et commenté ici.

Usage (entrepôt démarré, Power BI fermé) :  python powerbi/generer_pbip.py
Puis ouvrir powerbi/SmartGrid.pbip et cliquer "Actualiser".
Seuls la bibliothèque standard Python et psql sont utilisés.
Attention : relancer ce script écrase les retouches faites dans Power BI Desktop.
"""
import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

ICI = Path(__file__).resolve().parent
PSQL = r"C:\Program Files\PostgreSQL\18\bin\psql.exe"
SERVEUR, BASE = "localhost:5434", "smartgrid"
MODELE = ICI / "SmartGrid.SemanticModel"
RAPPORT = ICI / "SmartGrid.Report"
SCHEMAS = "https://developer.microsoft.com/json-schemas/fabric/"

# ---------------------------------------------------------------------------
# Charte graphique : les couleurs viennent du thème du projet (source unique)
# ---------------------------------------------------------------------------
THEME = json.loads((ICI / "theme_smartgrid.json").read_text(encoding="utf-8"))
BLEU, ENCRE = THEME["tableAccent"], THEME["foreground"]
VERT, ORANGE, ROUGE = THEME["good"], THEME["neutral"], THEME["bad"]   # réservées aux statuts
NUIT, GRIS, NEUTRE = "#10243E", "#A7B4C2", "#8A94A6"
# Une couleur fixe par segment sur toutes les pages. L'Administration est en turquoise et non
# en vert : le vert doit toujours vouloir dire "objectif atteint".
SEGMENTS = {"Ménage": "#1F6FB2", "Commerce": "#E8833A", "Administration": "#4BA3C7", "Industrie": "#7A5195"}
TRANCHES = {"Nuit": "#1B2B3A", "Matin": "#9EC5E8", "Après-midi": "#4BA3C7",
            "Pointe soir": "#C44569", "Soirée": "#7A5195"}
PERIODES = {"Avant la chute": GRIS, "Pendant la chute": ROUGE}


# ---------------------------------------------------------------------------
# Accès à l'entrepôt et écriture des fichiers
# ---------------------------------------------------------------------------
def sql(requete):
    """Exécute une requête avec psql et renvoie une liste de listes de textes."""
    env = dict(os.environ, PGPASSWORD="smartgrid", PGCLIENTENCODING="UTF8")
    sortie = subprocess.run(
        [PSQL, "-h", "localhost", "-p", "5434", "-U", "smartgrid", "-d", BASE, "-X", "-A", "-t",
         "-F", "\t", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        # Requête envoyée par l'entrée standard : sur la ligne de commande, Windows abîme les accents
        input=requete, env=env, capture_output=True, check=True, encoding="utf-8").stdout
    return [ligne.split("\t") for ligne in sortie.splitlines() if ligne]


def ecrire(chemin, contenu):
    """Écrit un fichier texte (ou un objet JSON) en UTF-8 sans BOM."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(contenu, str):
        contenu = json.dumps(contenu, ensure_ascii=False, indent=2)
    chemin.write_text(contenu, encoding="utf-8", newline="\n")


def guid(nom):
    """Identifiant stable : la même entrée donne toujours le même GUID (diff git propre)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "smartgrid/" + nom))


# ===========================================================================
# 1. MODÈLE SÉMANTIQUE
# ===========================================================================
# vue PostgreSQL (schéma pbi) -> nom de la table dans le modèle (celui du sujet)
NOMS = {
    "dim_date": "Dim_Date", "dim_temps": "Dim_Temps", "dim_region": "Dim_Region", "dim_zone": "Dim_Zone",
    "dim_type_client": "Dim_TypeClient", "dim_client": "Dim_Client", "dim_meteo": "Dim_Meteo",
    "dim_tarif": "Dim_Tarif", "dim_compteur": "Dim_Compteur", "fait_consommation": "Fait_Consommation",
    "facturation": "Fait_Facturation", "incidents": "Fait_Incidents", "profil_horaire": "Profil_Horaire",
    "meteo_conso": "Meteo_Conso", "kpi_objectifs": "KPI_Objectifs", "suspects": "Suspects",
    "courbe_suspects": "Courbe_Suspects", "historique_compteur": "Historique_Compteur",
}
TABLES = list(NOMS)


def dax_noms(formule):
    """Remplace les noms de vues par les noms de tables dans une formule DAX."""
    motif = r"\b(" + "|".join(NOMS) + r")\b(?=\s*[\[\),])"
    return re.sub(motif, lambda x: NOMS[x.group(1)], formule)

TYPES = {"int2": "int64", "int4": "int64", "int8": "int64", "float8": "double",
         "bool": "boolean", "date": "dateTime"}

# Tri d'une colonne texte selon une colonne numérique (sinon ordre alphabétique)
TRIS = {("dim_date", "nom_mois"): "mois", ("dim_date", "mois_court"): "mois",
        ("dim_date", "libelle_trimestre"): "trimestre",
        ("dim_temps", "heure_libelle"): "id_temps", ("dim_temps", "tranche"): "ordre_tranche",
        ("courbe_suspects", "heure_libelle"): "id_temps", ("kpi_objectifs", "libelle"): "ordre"}

HIERARCHIES = {
    "dim_date": ("Calendrier", [("Année", "annee"), ("Trimestre", "libelle_trimestre"),
                                ("Mois", "nom_mois"), ("Jour", "jour")]),
    "dim_zone": ("Géographie", [("Région", "nom_region"), ("Commune", "commune"), ("Quartier", "quartier")]),
    "dim_client": ("Clientèle", [("Segment", "segment"), ("Client", "nom_client")]),
    "courbe_suspects": ("Détail temporel", [("Semaine", "debut_semaine"), ("Jour", "date_complete"),
                                            ("Demi-heure", "heure_libelle")]),
}

# (table "plusieurs", colonne, table "un", colonne) - filtre unidirectionnel "un" -> "plusieurs"
RELATIONS = [
    # Consommation et facturation (schéma en flocon : Client -> Zone -> Région, Client -> Type)
    ("fait_consommation", "id_date", "dim_date", "id_date"),
    ("fait_consommation", "id_temps", "dim_temps", "id_temps"),
    ("fait_consommation", "id_client_sk", "dim_client", "id_client_sk"),
    ("fait_consommation", "sk_compteur", "dim_compteur", "sk_compteur"),
    ("fait_consommation", "sk_tarif", "dim_tarif", "sk_tarif"),
    ("facturation", "id_date", "dim_date", "id_date"),
    ("facturation", "id_client_sk", "dim_client", "id_client_sk"),
    ("dim_client", "id_zone", "dim_zone", "id_zone"),
    ("dim_client", "id_type_client", "dim_type_client", "id_type_client"),
    ("dim_zone", "id_region", "dim_region", "id_region"),
    # Incidents réseau
    ("incidents", "id_date", "dim_date", "id_date"),
    ("incidents", "id_temps", "dim_temps", "id_temps"),
    ("incidents", "id_zone", "dim_zone", "id_zone"),
    ("incidents", "id_meteo", "dim_meteo", "id_meteo"),
    # Profils et météo
    ("profil_horaire", "segment", "dim_type_client", "segment"),
    ("profil_horaire", "id_temps", "dim_temps", "id_temps"),
    ("meteo_conso", "date_complete", "dim_date", "date_complete"),
    ("meteo_conso", "nom_region", "dim_region", "nom_region"),
    ("meteo_conso", "segment", "dim_type_client", "segment"),
    # Contrôle des pertes : la sélection d'un compteur filtre sa courbe et son historique
    ("suspects", "id_client_sk", "dim_client", "id_client_sk"),
    ("courbe_suspects", "id_compteur", "suspects", "id_compteur"),
    ("historique_compteur", "id_compteur", "suspects", "id_compteur"),
]

# ---------------------------------------------------------------------------
# Mesures DAX : (dossier d'affichage, nom, formule, format, description)
# Les formules sur plusieurs lignes gardent leurs commentaires dans Power BI.
# ---------------------------------------------------------------------------
MESURES = []


def m(dossier, nom, dax, fmt=None, desc=""):
    MESURES.append((dossier, nom, dax_noms(dax.strip("\n")), fmt, desc))


D = "1. Consommation"
m(D, "Conso Compteurs MWh", "DIVIDE ( SUM ( fait_consommation[kwh] ), 1000 )", "#,0.0",
  "Énergie mesurée par les compteurs intelligents (2025)")
m(D, "Conso Facturée MWh", "DIVIDE ( SUM ( facturation[kwh_facture] ), 1000 )", "#,0.0",
  "Énergie facturée par l'ancien système (2024)")
m(D, "Conso MWh", """
// Compteurs intelligents quand ils existent, sinon facturation de l'ancien système :
// sans cela, la consommation 2024 serait vide et la variation incalculable
COALESCE ( [Conso Compteurs MWh], [Conso Facturée MWh] )""", "#,0.0", "Consommation totale, en MWh")
m(D, "Conso N-1", """
// Formule du sujet : même période, un an plus tôt (Dim_Date est marquée table de dates)
CALCULATE ( [Conso MWh], SAMEPERIODLASTYEAR ( dim_date[date_complete] ) )""", "#,0.0",
  "Consommation de la même période de l'année précédente, en MWh")
m(D, "Variation %", "DIVIDE ( [Conso MWh] - [Conso N-1], [Conso N-1] )",
  "+0.00 %;-0.00 %;0.00 %", "Croissance de la demande par rapport à l'année précédente")
m(D, "CA M FCFA", "DIVIDE ( SUM ( fait_consommation[montant_estime] ), 1000000 )", "#,0.0",
  "Chiffre d'affaires estimé avec le tarif en vigueur à la date de consommation (SCD 2)")
m(D, "Facteur de pointe", """
// Charge moyenne des 8 demi-heures de pointe / charge moyenne des 48 demi-heures
DIVIDE (
    DIVIDE ( CALCULATE ( SUM ( fait_consommation[kwh] ), dim_temps[est_pointe] = TRUE () ), 8 ),
    DIVIDE ( SUM ( fait_consommation[kwh] ), 48 )
)""", "0.000", "1 = pas de pointe marquée")
m(D, "Part HC %", """
// Formule du sujet : énergie des heures creuses / énergie totale
DIVIDE (
    CALCULATE ( [Conso MWh], dim_temps[est_heure_pleine] = FALSE () ),
    [Conso MWh]
)""", "0.00 %", "Part de l'énergie consommée en heures creuses")

D = "2. Qualité de service"
m(D, "Nb clients", """
// Une coupure touche une zone, pas un segment : le filtre Segment est ignoré
CALCULATE ( DISTINCTCOUNT ( dim_client[id_client] ), REMOVEFILTERS ( dim_type_client ) )""", "#,0",
  "Clients desservis : dénominateur du SAIDI et du SAIFI")
m(D, "SAIDI", """
// Formule du sujet : somme (durée x clients impactés) / nombre de clients
DIVIDE (
    SUMX ( incidents, incidents[duree_minutes] * incidents[nb_clients_impactes] ),
    [Nb clients]
)""", "#,0.0", "Durée moyenne de coupure subie par client, en minutes")
m(D, "SAIFI", "DIVIDE ( SUM ( incidents[nb_clients_impactes] ), [Nb clients] )", "0.00",
  "Nombre moyen de coupures subies par client")
m(D, "Nb coupures", "COUNTROWS ( incidents ) + 0", "#,0", "Nombre d'incidents réseau")
m(D, "Durée moyenne coupure min", "AVERAGE ( incidents[duree_minutes] )", "#,0.0", "Durée moyenne d'un incident")

D = "3. Contrôle des pertes"
m(D, "Taux suspects %", "DIVIDE ( COUNTROWS ( suspects ), DISTINCTCOUNT ( dim_client[id_client] ) )",
  "0.00 %", "Part des compteurs en chute de plus de 70 % hors suspension déclarée")
m(D, "Fraudes probables", "CALCULATE ( COUNTROWS ( suspects ), suspects[priorite] = 1 ) + 0", "#,0",
  "Chute inexpliquée : à contrôler sur le terrain")
m(D, "Pannes déclarées", "CALCULATE ( COUNTROWS ( suspects ), suspects[priorite] = 2 ) + 0", "#,0",
  "Chute expliquée par un compteur en panne")
m(D, "kWh suspects", "SUM ( courbe_suspects[kwh] )", "#,0.0", "Énergie des compteurs suspects sélectionnés")
m(D, "kWh moyen 30 min", "AVERAGE ( courbe_suspects[kwh] )", "0.000", "Courbe de charge à la demi-heure")

D = "4. Profils et météo"
m(D, "Charge moyenne 30 min", "DIVIDE ( SUM ( profil_horaire[kwh_total] ), SUM ( profil_horaire[nb_mesures] ) )",
  "0.000", "kWh moyen par compteur et par demi-heure")
m(D, "Indice de charge", """
// 1 = charge moyenne du segment : compare des segments de tailles très différentes
DIVIDE (
    [Charge moyenne 30 min],
    CALCULATE ( [Charge moyenne 30 min], REMOVEFILTERS ( dim_temps ) )
)""", "0.00", "Forme de la courbe de charge, indépendamment du volume")
m(D, "Profil MWh", "DIVIDE ( SUM ( profil_horaire[kwh_total] ), 1000 )", "#,0.0", "Énergie par tranche horaire")
m(D, "Température moyenne", "AVERAGE ( meteo_conso[temperature_moy] )", "0.0", "Température moyenne du jour (°C)")
m(D, "kWh par client et jour", "DIVIDE ( SUM ( meteo_conso[kwh] ), SUM ( meteo_conso[nb_clients] ) )", "0.00",
  "Consommation quotidienne moyenne d'un client")

D = "5. Objectifs et statuts"
m(D, "Périmètre filtré", """
// VRAI si la page porte sur une partie du réseau ou de l'année
ISFILTERED ( dim_region[nom_region] )
    || ISFILTERED ( dim_zone[quartier] )
    || ISFILTERED ( dim_type_client[segment] )
    || ISFILTERED ( dim_date[nom_mois] )
    || ISFILTERED ( dim_date[mois_court] )""", None,
  "Les objectifs de volume sont fixés pour le réseau entier et l'année entière")
m(D, "Valeur KPI", """
// Une seule mesure pour les 8 lignes du tableau : la ligne courante choisit le calcul
SWITCH (
    SELECTEDVALUE ( kpi_objectifs[code_kpi] ),
    "conso_mwh", [Conso MWh],
    "variation_n1_pct", [Variation %] * 100,
    "facteur_pointe", [Facteur de pointe],
    "part_hc_pct", [Part HC %] * 100,
    "saidi_min_client", [SAIDI],
    "saifi_coupures_client", [SAIFI],
    "taux_suspects_pct", [Taux suspects %] * 100,
    "ca_millions_fcfa", [CA M FCFA]
)""", "#,0.00", "Valeur réalisée de l'indicateur de la ligne")
m(D, "Objectif KPI", "SELECTEDVALUE ( kpi_objectifs[objectif] )", "#,0.##", "Cible fixée avec la direction")
m(D, "Statut KPI", """
// Même règle que la vue SQL mart.v_kpi_tableau
VAR v = [Valeur KPI]
VAR o = [Objectif KPI]
VAR s = SELECTEDVALUE ( kpi_objectifs[seuil_orange] )
VAR hausse = SELECTEDVALUE ( kpi_objectifs[sens] ) = "hausse"
// Un volume (MWh, FCFA) filtré ne se compare pas à l'objectif du réseau entier
VAR volume = SELECTEDVALUE ( kpi_objectifs[code_kpi] ) IN { "conso_mwh", "ca_millions_fcfa" }
RETURN
    SWITCH (
        TRUE (),
        ISBLANK ( o ) || ISBLANK ( v ), BLANK (),
        volume && [Périmètre filtré], "n/a",
        ( hausse && v >= o ) || ( NOT hausse && v <= o ), "Vert",
        ( hausse && v >= s ) || ( NOT hausse && v <= s ), "Orange",
        "Rouge"
    )""", None, "Vert, Orange, Rouge ou n/a")
m(D, "Couleur statut", f"""
SWITCH ( [Statut KPI], "Vert", "{VERT}", "Orange", "{ORANGE}", "Rouge", "{ROUGE}", "{NEUTRE}" )""", None,
  "Couleur associée au statut")
m(D, "Atteinte KPI %", """
IF (
    [Statut KPI] <> "n/a",
    IF (
        SELECTEDVALUE ( kpi_objectifs[sens] ) = "hausse",
        DIVIDE ( [Valeur KPI], [Objectif KPI] ),
        DIVIDE ( [Objectif KPI], [Valeur KPI] )
    )
)""", "0 %", "100 % ou plus = objectif atteint")
m(D, "Sous-titre KPI", """
VAR o = [Objectif KPI]
VAR cible = FORMAT ( o, IF ( o = INT ( o ), "#,0", "#,0.00" ), "fr-FR" )
RETURN
    SWITCH (
        [Statut KPI],
        "Vert", "✔ objectif " & cible & " atteint",
        "Orange", "▲ proche de l'objectif " & cible,
        "Rouge", "✖ loin de l'objectif " & cible,
        "Sélection partielle : objectif réseau non comparable"
    )""", None, "Phrase affichée sous chaque carte")

# Une mesure de sous-titre et de couleur par carte KPI
CARTES_KPI = [("Conso", "conso_mwh"), ("Variation", "variation_n1_pct"), ("CA", "ca_millions_fcfa"),
              ("SAIDI", "saidi_min_client"), ("Suspects", "taux_suspects_pct")]
for court, code in CARTES_KPI:
    m("6. Habillage", f"Sous-titre {court}",
      f'CALCULATE ( [Sous-titre KPI], kpi_objectifs[code_kpi] = "{code}" )')
    m("6. Habillage", f"Couleur {court}",
      f'CALCULATE ( [Couleur statut], kpi_objectifs[code_kpi] = "{code}" )')

D = "6. Habillage"
# --- Titres "messages" : recalculés à chaque clic sur un filtre ou un visuel -------------
m(D, "Périmètre", """
VAR r = IF ( ISFILTERED ( dim_region[nom_region] ),
             CONCATENATEX ( VALUES ( dim_region[nom_region] ), dim_region[nom_region], ", " ),
             "Tout le réseau" )
VAR z = IF ( ISFILTERED ( dim_zone[quartier] ),
             " · " & CONCATENATEX ( VALUES ( dim_zone[quartier] ), dim_zone[quartier], ", " ), "" )
VAR s = IF ( ISFILTERED ( dim_type_client[segment] ),
             " · " & CONCATENATEX ( VALUES ( dim_type_client[segment] ), dim_type_client[segment], ", " ), "" )
VAR mo = IF ( ISFILTERED ( dim_date[nom_mois] ),
             " · " & CONCATENATEX ( VALUES ( dim_date[nom_mois] ), dim_date[nom_mois], ", " ), "" )
RETURN r & z & s & mo""")
m(D, "Message stratégique", """
VAR rouges =
    COUNTROWS ( FILTER ( ALL ( kpi_objectifs[code_kpi] ), [Statut KPI] = "Rouge" ) ) + 0
RETURN
    [Périmètre] & " · demande " & FORMAT ( [Variation %], "+0.0 %;-0.0 %", "fr-FR" )
        & " vs 2024 · " & rouges & " indicateur(s) sur 8 au rouge" """)
m(D, "Message tactique", """
VAR top3 =
    CONCATENATEX (
        TOPN ( 3, VALUES ( dim_zone[quartier] ), [SAIDI], DESC ),
        dim_zone[quartier], ", ", [SAIDI], DESC
    )
RETURN [Périmètre] & " · coupures les plus longues : " & top3""")
m(D, "Message opérationnel", """
[Périmètre] & " · " & [Fraudes probables] & " compteur(s) à contrôler en priorité et "
    & [Pannes déclarées] & " panne(s) déclarée(s) · clic sur une ligne pour filtrer, clic droit > Extraire" """)
m(D, "Message détail", """
IF (
    HASONEVALUE ( suspects[id_compteur] ),
    SELECTEDVALUE ( suspects[id_compteur] ) & " · " & SELECTEDVALUE ( suspects[nom_client] )
        & " · " & SELECTEDVALUE ( suspects[quartier] )
        & " · chute de " & FORMAT ( SELECTEDVALUE ( suspects[baisse_pct] ), "0.0", "fr-FR" ) & " %",
    "Ouvrir cette page par un clic droit sur un compteur (Extraire)"
)""")
m(D, "Titre évolution", """
VAR mois = VALUES ( dim_date[mois_court] )
VAR n = COUNTROWS ( FILTER ( mois, [Conso MWh] > [Conso N-1] ) ) + 0
RETURN "La consommation dépasse 2024 sur " & n & " mois sur " & COUNTROWS ( mois ) & " (MWh)" """)
m(D, "Titre CA", """
VAR top1 = TOPN ( 1, ALLSELECTED ( dim_region[nom_region] ), [CA M FCFA] )
VAR part =
    DIVIDE ( CALCULATE ( [CA M FCFA], top1 ), CALCULATE ( [CA M FCFA], ALLSELECTED ( dim_region[nom_region] ) ) )
VAR nb = COUNTROWS ( ALLSELECTED ( dim_region[nom_region] ) )
RETURN
    // une seule région filtrée : « en tête : 100 % » n'aurait aucun sens, on donne le montant
    IF (
        nb = 1,
        SELECTEDVALUE ( dim_region[nom_region] ) & " : "
            & FORMAT ( [CA M FCFA], "0.0", "fr-FR" ) & " M FCFA de chiffre d'affaires",
        CONCATENATEX ( top1, dim_region[nom_region] ) & " en tête : "
            & FORMAT ( part, "0 %", "fr-FR" ) & " du chiffre d'affaires (M FCFA)"
    )""")
m(D, "Titre pointe", """
VAR f =
    CALCULATE (
        DIVIDE (
            CALCULATE ( [Charge moyenne 30 min], dim_temps[tranche] = "Pointe soir" ),
            CALCULATE ( [Charge moyenne 30 min], REMOVEFILTERS ( dim_temps ) )
        ),
        dim_type_client[segment] = "Ménage"
    )
RETURN "De 18 h à 22 h, les ménages consomment " & FORMAT ( f, "0.0", "fr-FR" ) & " fois leur moyenne" """)
m(D, "Titre tranches", """
VAR part =
    CALCULATE (
        DIVIDE ( CALCULATE ( [Profil MWh], dim_temps[tranche] = "Pointe soir" ), [Profil MWh] ),
        dim_type_client[segment] = "Ménage"
    )
RETURN "La pointe du soir pèse " & FORMAT ( part, "0 %", "fr-FR" ) & " de l'énergie des ménages" """)
m(D, "Titre météo", """
// Droite de régression sur les points (jour, région) des ménages
VAR points =
    CALCULATETABLE (
        ADDCOLUMNS (
            SUMMARIZE ( meteo_conso, meteo_conso[date_complete], meteo_conso[nom_region] ),
            "@x", [Température moyenne],
            "@y", [kWh par client et jour]
        ),
        dim_type_client[segment] = "Ménage"
    )
VAR mx = AVERAGEX ( points, [@x] )
VAR my = AVERAGEX ( points, [@y] )
VAR sxy = SUMX ( points, ( [@x] - mx ) * ( [@y] - my ) )
VAR sxx = SUMX ( points, ( [@x] - mx ) * ( [@x] - mx ) )
VAR syy = SUMX ( points, ( [@y] - my ) * ( [@y] - my ) )
RETURN
    "Ménages : " & FORMAT ( DIVIDE ( sxy, sxx ), "+0.00;-0.00", "fr-FR" ) & " kWh par jour et par °C (r = "
        & FORMAT ( DIVIDE ( sxy, SQRT ( sxx * syy ) ), "0.00", "fr-FR" ) & ")" """)
m(D, "Titre SAIDI", """
VAR top1 = TOPN ( 1, VALUES ( dim_zone[quartier] ), [SAIDI], DESC )
RETURN
    CONCATENATEX ( top1, dim_zone[quartier] ) & " : " & FORMAT ( CALCULATE ( [SAIDI], top1 ), "#,0", "fr-FR" )
        & " min de coupure par client, priorité de maintenance" """)
m(D, "Titre suspects", """
[Fraudes probables] & " fraudes probables et " & [Pannes déclarées]
    & " pannes, fraudes d'abord, puis par baisse décroissante" """)
m(D, "Titre courbe", """
VAR avant = CALCULATE ( [kWh moyen 30 min], courbe_suspects[periode] = "Avant la chute" )
VAR pendant = CALCULATE ( [kWh moyen 30 min], courbe_suspects[periode] = "Pendant la chute" )
RETURN "Pendant la chute, il reste " & FORMAT ( DIVIDE ( pendant, avant ), "0 %", "fr-FR" )
    & " de la consommation habituelle" """)
m(D, "Titre hebdo", """
IF (
    HASONEVALUE ( suspects[id_compteur] ),
    SELECTEDVALUE ( suspects[id_compteur] ) & " : consommation hebdomadaire (kWh)",
    "Cumul des compteurs suspects (cliquer sur une ligne pour en isoler un)"
)""")
m(D, "Titre infobulle zone", """
SELECTEDVALUE ( dim_zone[quartier], "Plusieurs zones" ) & " · " & SELECTEDVALUE ( dim_zone[nom_region], "" )""")
m(D, "Titre infobulle segment", """
SELECTEDVALUE ( dim_type_client[segment], "Tous les segments" )
    & " · " & SELECTEDVALUE ( dim_region[nom_region], "Tout le réseau" )""")

D = "7. Contrôle DAX = SQL"
m(D, "Valeur entrepôt (SQL)", "SELECTEDVALUE ( kpi_objectifs[valeur_sql] )", "#,0.00",
  "Valeur calculée par la vue SQL mart.v_kpi_annuel")
m(D, "Écart DAX - SQL", """
// Comparaison à la précision de la vue SQL (1 à 3 décimales selon l'indicateur)
ROUND ( [Valeur KPI], SELECTEDVALUE ( kpi_objectifs[decimales] ) ) - [Valeur entrepôt (SQL)]""",
  "#,0.000", "0 = le modèle Power BI reproduit exactement l'entrepôt")
m(D, "Indicateurs conformes", """
VAR ok =
    COUNTROWS ( FILTER ( ALL ( kpi_objectifs[code_kpi] ), ABS ( [Écart DAX - SQL] ) < 0.0005 ) ) + 0
RETURN ok & " / " & COUNTROWS ( ALL ( kpi_objectifs[code_kpi] ) ) & " indicateurs identiques" """)
m(D, "Écart contrôle CA %", """
// Recalcule le CA ligne à ligne avec le prix de la version de tarif (SCD 2) en vigueur
VAR recalcul =
    SUMX (
        fait_consommation,
        fait_consommation[kwh]
            * IF ( RELATED ( dim_temps[est_heure_pleine] ),
                   RELATED ( dim_tarif[prix_kwh_hp] ), RELATED ( dim_tarif[prix_kwh_hc] ) )
    )
VAR entrepot = SUM ( fait_consommation[montant_estime] )
RETURN DIVIDE ( recalcul - entrepot, entrepot )""", "0.0000 %",
  "0 % = le chiffre d'affaires de l'entrepôt applique bien le bon tarif à la bonne date")


def q(nom):
    """Nom TMDL entre apostrophes s'il contient autre chose que lettres, chiffres ou _."""
    return nom if nom.replace("_", "").isalnum() else "'" + nom.replace("'", "''") + "'"


def table_tmdl(table, colonnes):
    """Décrit une table importée : colonnes typées, hiérarchie et requête Power Query."""
    t = [f"table {NOMS[table]}", f"\tlineageTag: {guid(table)}"]
    if table == "dim_date":
        t.append("\tdataCategory: Time")                     # table de dates officielle
    t.append("")
    for nom, typ in colonnes:
        dax = TYPES.get(typ, "string")
        t += [f"\tcolumn {nom}", f"\t\tdataType: {dax}"]
        if nom.startswith(("id_", "sk_")) and nom not in ("id_compteur", "id_client"):
            t.append("\t\tisHidden")                          # clés techniques masquées
        elif nom in ("ordre", "ordre_tranche", "priorite", "decimales", "valeur_sql"):
            t.append("\t\tisHidden")
        if table == "dim_date" and nom == "date_complete":
            t.append("\t\tisKey")
        if dax == "dateTime":
            t.append("\t\tformatString: dd/MM/yyyy")
        if nom == "baisse_pct":
            t.append("\t\tformatString: 0.0")
        if nom == "heure_decimale":
            t.append('\t\tformatString: 0" h"')
        if nom in ("latitude", "longitude"):
            t.append(f"\t\tdataCategory: {nom.capitalize()}")
        t += [f"\t\tlineageTag: {guid(table + '.' + nom)}", "\t\tsummarizeBy: none", f"\t\tsourceColumn: {nom}"]
        if (table, nom) in TRIS:
            t.append(f"\t\tsortByColumn: {TRIS[(table, nom)]}")
        t.append("")
    if table in HIERARCHIES:
        nom_h, niveaux = HIERARCHIES[table]
        t += [f"\thierarchy {q(nom_h)}", f"\t\tlineageTag: {guid(table + '/h')}", ""]
        for niveau, col_ in niveaux:
            t += [f"\t\tlevel {q(niveau)}", f"\t\t\tlineageTag: {guid(table + '/h/' + col_)}",
                  f"\t\t\tcolumn: {col_}", ""]
    liste = ", ".join(f'"{c}"' for c, _ in colonnes)
    t += [f"\tpartition {NOMS[table]} = m", "\t\tmode: import", "\t\tsource =",
          "\t\t\t\tlet",
          "\t\t\t\t    // Connexion à l'entrepôt ; serveur et base sont des paramètres",
          "\t\t\t\t    Source = PostgreSQL.Database(Serveur, Base),",
          f'\t\t\t\t    Vue = Source{{[Schema="pbi", Item="{table}"]}}[Data],',
          "\t\t\t\t    // On ne garde que les colonnes utiles (pas les colonnes de navigation)",
          f"\t\t\t\t    Colonnes = Table.SelectColumns(Vue, {{{liste}}})",
          "\t\t\t\tin",
          "\t\t\t\t    Colonnes", ""]
    return "\n".join(t)


def mesures_tmdl():
    """Table dédiée aux mesures, rangées par dossier."""
    t = ["table _Mesures", f"\tlineageTag: {guid('Mesures')}", ""]
    for dossier, nom, dax, fmt, desc in MESURES:
        if desc:
            t.append(f"\t/// {desc}")
        lignes = dax.split("\n")
        if len(lignes) == 1:
            t.append(f"\tmeasure {q(nom)} = {dax}")
        else:
            t.append(f"\tmeasure {q(nom)} =")
            t += [f"\t\t\t{ligne}" for ligne in lignes]
        if fmt:
            t.append(f"\t\tformatString: {fmt}")
        t += [f"\t\tdisplayFolder: {dossier}", f"\t\tlineageTag: {guid('m/' + nom)}", ""]
    t += ["\tcolumn Colonne", "\t\tdataType: string", "\t\tisHidden",
          f"\t\tlineageTag: {guid('Mesures.Colonne')}", "\t\tsummarizeBy: none", "\t\tsourceColumn: Colonne", "",
          "\tpartition _Mesures = m", "\t\tmode: import",
          '\t\tsource = #table(type table [Colonne = text], {})', ""]
    return "\n".join(t)


# Disposition de la vue Modèle (capture E3) : dimensions autour des faits, flocon à gauche
DISPOSITION = {
    "dim_region": (0, 0), "dim_zone": (0, 300), "dim_type_client": (300, 0), "dim_client": (300, 300),
    "fait_consommation": (660, 300), "facturation": (660, 20), "incidents": (660, 620),
    "dim_date": (1000, 120), "dim_temps": (1000, 460), "dim_tarif": (660, 900), "dim_compteur": (340, 640),
    "dim_meteo": (1000, 800), "profil_horaire": (1340, 420), "meteo_conso": (1340, 120),
    "suspects": (0, 640), "courbe_suspects": (0, 960), "historique_compteur": (340, 960),
    "kpi_objectifs": (1680, 120),
}


def generer_modele():
    colonnes = {t: [] for t in TABLES}
    for table, col_, typ in sql(
            "SELECT table_name, column_name, udt_name FROM information_schema.columns "
            "WHERE table_schema = 'pbi' ORDER BY table_name, ordinal_position"):
        colonnes[table].append((col_, typ))
    d = MODELE / "definition"
    ecrire(MODELE / "definition.pbism", {
        "$schema": SCHEMAS + "item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.0", "settings": {}})
    ecrire(d / "database.tmdl", "database\n\tcompatibilityLevel: 1600\n")
    modele = ["model Model", "\tculture: fr-FR", "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
              "\tdiscourageImplicitMeasures", "",
              "annotation __PBI_TimeIntelligenceEnabled = 0", ""]   # pas de tables de dates automatiques
    modele += [f"ref table {t}" for t in [NOMS[t] for t in TABLES] + ["_Mesures"]] + [""]
    ecrire(d / "model.tmdl", "\n".join(modele))
    ecrire(d / "expressions.tmdl", "".join(
        f'expression {nom} = "{val}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]\n'
        f"\tlineageTag: {guid('p/' + nom)}\n\n" for nom, val in (("Serveur", SERVEUR), ("Base", BASE))))
    ecrire(d / "relationships.tmdl", "".join(
        f"relationship {guid(f'{a}.{b}>{c}.{e}')}\n\tfromColumn: {NOMS[a]}.{b}\n\ttoColumn: {NOMS[c]}.{e}\n\n"
        for a, b, c, e in RELATIONS))
    for t in TABLES:
        ecrire(d / "tables" / f"{NOMS[t]}.tmdl", table_tmdl(t, colonnes[t]))
    ecrire(d / "tables" / "_Mesures.tmdl", mesures_tmdl())
    noeuds = [{"location": {"x": x, "y": y}, "nodeIndex": NOMS[t], "nodeLineageTag": guid(t),
               "size": {"height": 260, "width": 234}, "zIndex": 0} for t, (x, y) in DISPOSITION.items()]
    ecrire(MODELE / "diagramLayout.json", {"version": "1.1.0", "diagrams": [{
        "ordinal": 0, "scrollPosition": {"x": 0, "y": 0}, "nodes": noeuds, "name": "Toutes les tables",
        "zoomValue": 55, "pinKeyFieldsToTop": True, "showExtraHeaderInfo": False,
        "hideKeyFieldsWhenCollapsed": False, "tablesLocked": False}],
        "selectedDiagram": "Toutes les tables", "defaultDiagram": "Toutes les tables"})


# ===========================================================================
# 2. RAPPORT : briques de base du format PBIR
# ===========================================================================
def col(table, nom, titre=None):
    f = {"Column": {"Expression": {"SourceRef": {"Entity": NOMS[table]}}, "Property": nom}}
    p = {"field": f, "queryRef": f"{NOMS[table]}.{nom}", "nativeQueryRef": nom}
    if titre:
        p["displayName"] = titre
    return p


def moyenne(table, nom, titre=None):
    """Colonne agrégée par la moyenne (exigé par la carte pour latitude et longitude)."""
    champ = col(table, nom)["field"]
    p = {"field": {"Aggregation": {"Expression": champ, "Function": 1}},      # 1 = moyenne
         "queryRef": f"Avg({NOMS[table]}.{nom})", "nativeQueryRef": f"Moyenne de {nom}"}
    if titre:
        p["displayName"] = titre
    return p


def mes(nom, titre=None):
    f = {"Measure": {"Expression": {"SourceRef": {"Entity": "_Mesures"}}, "Property": nom}}
    p = {"field": f, "queryRef": f"_Mesures.{nom}", "nativeQueryRef": nom}
    if titre:
        p["displayName"] = titre
    return p


def lit(v):
    """Littéral PBIR : texte entre apostrophes, booléen, nombre suffixé D."""
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, (int, float)):
        s = f"{v}D"
    else:
        s = "'" + v.replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def dyn(mesure):
    """Propriété calculée par une mesure (titre, couleur, sous-titre)."""
    return {"expr": mes(mesure)["field"]}


def couleur(c):
    return {"solid": {"color": lit(c)}}


def couleur_mesure(mesure):
    return {"solid": {"color": dyn(mesure)}}


def props(**k):
    return [{"properties": k}]


def filtre(table, nom, valeurs):
    """Filtre "est l'une de ces valeurs" (entier : suffixe L, texte : apostrophes)."""
    def litteral(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        return f"{v}L" if isinstance(v, int) else "'" + v.replace("'", "''") + "'"
    litteraux = [[{"Literal": {"Value": litteral(v)}}] for v in valeurs]
    return {"name": "f_" + guid(f"{table}{nom}{valeurs}")[:12],
            "field": col(table, nom)["field"], "type": "Categorical",
            "filter": {"Version": 2, "From": [{"Name": "t", "Entity": NOMS[table], "Type": 0}],
                       "Where": [{"Condition": {"In": {
                           "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "t"}},
                                                       "Property": nom}}],
                           "Values": litteraux}}}]}}


def couleurs_series(table, nom, palette):
    """Impose une couleur à chaque valeur de la légende."""
    return [{"properties": {"fill": couleur(c)},
             "selector": {"data": [{"scopeId": {"Comparison": {
                 "ComparisonKind": 0,
                 "Left": {"Column": {"Expression": {"SourceRef": {"Entity": NOMS[table]}}, "Property": nom}},
                 "Right": {"Literal": {"Value": f"'{v}'"}}}}}]}}
            for v, c in palette.items()]


def couleurs_mesures(**k):
    """Couleur fixe par mesure : couleurs_mesures(**{"Conso MWh": BLEU})."""
    return [{"properties": {"fill": couleur(c)}, "selector": {"metadata": f"_Mesures.{n}"}} for n, c in k.items()]


def degrade(entree, clair, fonce):
    """Couleur proportionnelle à la valeur (du clair au foncé)."""
    return {"solid": {"color": {"expr": {"FillRule": {"Input": entree["field"], "FillRule": {"linearGradient2": {
        "min": {"color": {"Literal": {"Value": f"'{clair}'"}}},
        "max": {"color": {"Literal": {"Value": f"'{fonce}'"}}},
        "nullColoringStrategy": {"strategy": {"Literal": {"Value": "'asZero'"}}}}}}}}}}


TOUTES_LES_LIGNES = [{"dataViewWildcard": {"matchingOption": 1}}]


def barres(reference, c):
    """Barres de données dans une colonne de tableau."""
    return {"properties": {"dataBars": {"positiveColor": couleur(c), "negativeColor": couleur(c),
                                        "axisColor": couleur(GRIS), "reverseDirection": lit(False),
                                        "hideText": lit(False)}},
            "selector": {"metadata": reference}}


class Page:
    """Une page du rapport et la liste de ses visuels."""

    def __init__(self, cle, titre, largeur=1280, hauteur=720):
        self.cle, self.titre, self.visuels, self.extra = cle, titre, [], {}
        self.largeur, self.hauteur, self.interactions = largeur, hauteur, []

    def ajouter(self, type_, x, y, w, h, roles=None, titre=None, sous_titre=None, objets=None,
                conteneur=None, filtres=None, tri=None, infobulle=None, alt=None, synchro=None):
        n = f"{self.cle}_v{len(self.visuels):02d}"
        v = {"visualType": type_, "drillFilterOtherVisuals": True}
        if roles:
            # Dans un tableau, marquer une colonne "active" masque les autres : on ne le fait
            # que pour les axes des graphiques
            if type_ != "tableEx":
                roles = {r: [{"active": True, **x} if "Column" in x["field"] else x for x in ps]
                         for r, ps in roles.items()}
            v["query"] = {"queryState": {r: {"projections": p} for r, p in roles.items()}}
            if tri:
                tris = tri if isinstance(tri, list) else [tri]
                v["query"]["sortDefinition"] = {
                    "sort": [{"field": c["field"], "direction": sens} for c, sens in tris],
                    "isDefaultSort": False}
        if objets:
            v["objects"] = objets
        if synchro:                                   # même filtre sur plusieurs pages
            v["syncGroup"] = {"groupName": synchro, "fieldChanges": True, "filterChanges": True}
        vco = dict(conteneur or {})
        if titre:                                     # texte fixe, ou mesure préfixée par "="
            texte = dyn(titre[1:]) if titre.startswith("=") else lit(titre)
            vco["title"] = props(show=lit(True), text=texte, titleWrap=lit(True))
            alt = alt or (titre[1:] if titre.startswith("=") else titre)
        if sous_titre:
            vco["subTitle"] = props(show=lit(True), text=dyn(sous_titre), fontSize=lit(8),
                                    fontColor=couleur("#5B6775"), titleWrap=lit(True))
        if infobulle:                                 # page d'infobulle au survol
            vco["visualTooltip"] = props(show=lit(True), type=lit("Canvas"), section=lit(infobulle))
        if alt:                                       # texte de remplacement (accessibilité)
            vco["general"] = props(altText=lit(alt))
        if vco:
            v["visualContainerObjects"] = vco
        doc = {"$schema": SCHEMAS + "item/report/definition/visualContainer/2.0.0/schema.json", "name": n,
               "position": {"x": x, "y": y, "z": len(self.visuels) * 100, "width": w, "height": h,
                            "tabOrder": len(self.visuels) * 100},
               "visual": v}
        if filtres:
            doc["filterConfig"] = {"filters": filtres}
        self.visuels.append(doc)
        return n

    def entete(self, titre, mesure_message):
        """Bandeau bleu nuit : nom de la vue (fixe) et message (recalculé à chaque filtre)."""
        sans_cadre = {"border": props(show=lit(False)), "dropShadow": props(show=lit(False)),
                      "background": props(show=lit(False)),
                      "padding": props(top=lit(1), bottom=lit(0), left=lit(16), right=lit(12)),
                      "title": props(show=lit(True), text=lit(titre), fontSize=lit(16),
                                     fontColor=couleur("#FFFFFF")),
                      "subTitle": props(show=lit(True), text=dyn(mesure_message), fontSize=lit(10),
                                        fontColor=couleur("#C9D6E8"))}
        self.ajouter("textbox", 0, 0, self.largeur - 80, 64,
                     objets={"general": props(paragraphs=[{"textRuns": [{"value": ""}]}])},
                     conteneur=sans_cadre)

    def navigation(self, largeur=420):
        """Boutons de page ; les pages masquées (détail, infobulles) n'y figurent pas."""
        self.ajouter("pageNavigator", 16, 74, largeur, 40,
                     objets={"pages": props(showHiddenPages=lit(False), showTooltipPages=lit(False))},
                     conteneur={"background": props(show=lit(False)), "border": props(show=lit(False)),
                                "padding": props(top=lit(0), bottom=lit(0), left=lit(0), right=lit(0))})

    def segment(self, x, w, table, nom, titre, synchro, boutons=False):
        """Filtre : liste déroulante, ou rangée de boutons."""
        objets = {"data": props(mode=lit("Basic" if boutons else "Dropdown")),
                  "header": props(show=lit(False)), "items": props(textSize=lit(8))}
        if boutons:
            objets["general"] = props(orientation=lit(1))        # 1 = horizontal
        conteneur = {"padding": props(top=lit(2), bottom=lit(0), left=lit(8), right=lit(8))}
        if not boutons:
            # liste déroulante : titre compact et aucun espace perdu, sinon la liste est rognée
            conteneur = {"padding": props(top=lit(0), bottom=lit(0), left=lit(6), right=lit(6)),
                         "title": props(show=lit(True), text=lit(titre), fontSize=lit(8)),
                         "spacing": props(customizeSpacing=lit(True), spaceBelowTitle=lit(0),
                                          verticalSpacing=lit(0)),
                         "visualHeader": props(show=lit(False))}
        self.ajouter("slicer", x, 68, w, 54, {"Values": [col(table, nom, titre)]}, objets=objets,
                     titre=None, synchro=synchro, alt=f"Filtre {titre}",
                     conteneur=conteneur)

    def effacer_filtres(self, x=1160, w=104):
        self.ajouter("actionButton", x, 74, w, 40,
                     objets={"text": [{"properties": {"show": lit(True)}},
                                      {"properties": {"text": lit("↺ Réinitialiser"), "fontSize": lit(9)},
                                       "selector": {"id": "default"}}],
                             "icon": [{"properties": {"show": lit(False)}, "selector": {"id": "default"}}]},
                     conteneur={"visualLink": props(show=lit(True), type=lit("ClearAllSlicers"))},
                     alt="Effacer tous les filtres")

    def carte(self, x, y, w, h, mesure, titre, sous_titre=None, couleur_de=None, couleur_fixe=ENCRE,
              filtres=None):
        """Indicateur en grand chiffre ; sa couleur suit le statut de l'objectif."""
        teinte = couleur_mesure(couleur_de) if couleur_de else couleur(couleur_fixe)
        self.ajouter("card", x, y, w, h, {"Values": [mes(mesure)]}, titre=titre, sous_titre=sous_titre,
                     objets={"labels": props(fontSize=lit(24), color=teinte, labelDisplayUnits=lit(1)),
                             "categoryLabels": props(show=lit(False))}, filtres=filtres)

    def ecrire(self):
        d = RAPPORT / "definition" / "pages" / self.cle
        page = {"$schema": SCHEMAS + "item/report/definition/page/2.0.0/schema.json",
                "name": self.cle, "displayName": self.titre, "displayOption": "FitToPage",
                "height": self.hauteur, "width": self.largeur}
        page.update(self.extra)
        if self.cle in FONDS:                                  # image de fond de la page
            fichier = f"fond_{self.cle}.svg"
            page["objects"] = {"background": props(image={"image": {
                "name": lit(fichier),
                "url": {"expr": {"ResourcePackageItem": {
                    "PackageName": "RegisteredResources", "PackageType": 1, "ItemName": fichier}}},
                "scaling": lit("Fit")}}, transparency=lit(0))}
        if self.interactions:
            page["visualInteractions"] = self.interactions
        ecrire(d / "page.json", page)
        for v in self.visuels:
            ecrire(d / "visuals" / v["name"] / "visual.json", v)


# ===========================================================================
# 3. LES PAGES
# ===========================================================================
def page_strategique():
    p = Page("p1_strategique", "1. Stratégique")
    p.entete("Vue stratégique · Direction générale · 2025", "Message stratégique")
    p.navigation()
    p.segment(444, 416, "dim_type_client", "segment", "Segment", "Segment", boutons=True)
    p.segment(866, 160, "dim_region", "nom_region", "Région", "Region")
    p.effacer_filtres()

    cartes = [("Conso MWh", "Consommation (MWh)", "Conso"), ("Variation %", "Variation vs 2024", "Variation"),
              ("CA M FCFA", "CA estimé (M FCFA)", "CA"), ("SAIDI", "SAIDI (min / client)", "SAIDI"),
              ("Taux suspects %", "Compteurs suspects", "Suspects")]
    for i, (mesure, titre, court) in enumerate(cartes):
        p.carte(16 + i * 252, 126, 240, 108, mesure, titre, f"Sous-titre {court}", f"Couleur {court}")

    p.ajouter("lineChart", 16, 242, 618, 236,
              {"Category": [col("dim_date", "mois_court", "Mois")],
               "Y": [mes("Conso MWh", "2025"), mes("Conso N-1", "2024 (N-1)")],
               "Tooltips": [mes("Variation %", "Variation"), mes("CA M FCFA", "CA (M FCFA)")]},
              titre="=Titre évolution",
              objets={"dataPoint": couleurs_mesures(**{"Conso MWh": BLEU, "Conso N-1": GRIS}),
                      "valueAxis": props(start=lit(400), showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False)),
                      "lineStyles": props(showMarker=lit(True), strokeWidth=lit(3))},
              tri=(col("dim_date", "mois_court"), "Ascending"))

    p.ajouter("tableEx", 646, 242, 618, 236,
              {"Values": [col("kpi_objectifs", "libelle", "Indicateur"), mes("Valeur KPI", "Réalisé"),
                          mes("Objectif KPI", "Objectif"), mes("Statut KPI", "Statut"),
                          mes("Atteinte KPI %", "Atteinte"), col("kpi_objectifs", "unite", "Unité"),
                          col("kpi_objectifs", "proprietaire", "Responsable")]},
              titre="Les 8 indicateurs et leurs objectifs",
              objets={"values": [{"properties": {"backColor": couleur_mesure("Couleur statut"),
                                                 "fontColor": couleur("#FFFFFF")},
                                  "selector": {"data": TOUTES_LES_LIGNES, "metadata": "_Mesures.Statut KPI"}}],
                      "columnFormatting": [barres("_Mesures.Atteinte KPI %", "#9EC5E8")],
                      "total": props(totals=lit(False)),
                      "grid": props(textSize=lit(8), rowPadding=lit(1))},
              tri=(col("kpi_objectifs", "libelle"), "Ascending"))

    p.ajouter("columnChart", 16, 486, 618, 226,
              {"Category": [col("dim_region", "nom_region", "Région")],
               "Series": [col("dim_type_client", "segment", "Segment")], "Y": [mes("CA M FCFA")]},
              titre="=Titre CA", infobulle="t_segment",
              objets={"dataPoint": couleurs_series("dim_type_client", "segment", SEGMENTS),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False))})

    p.ajouter("map", 646, 486, 618, 226,
              {"Category": [col("dim_zone", "quartier", "Zone")], "Y": [moyenne("dim_zone", "latitude", "Latitude")],
               "X": [moyenne("dim_zone", "longitude", "Longitude")], "Size": [mes("Conso MWh")]},
              titre="25 zones : taille = consommation, couleur = SAIDI (rouge foncé = pire)",
              infobulle="t_zone",
              objets={"dataPoint": [{"properties": {"fill": degrade(mes("SAIDI"), "#F6C6C6", "#8E1B1B")},
                                     "selector": {"data": TOUTES_LES_LIGNES}}]})
    return p


def page_tactique():
    p = Page("p2_tactique", "2. Tactique")
    p.entete("Vue tactique · Directions commerciale et technique", "Message tactique")
    p.navigation()
    p.segment(444, 416, "dim_type_client", "segment", "Segment", "Segment", boutons=True)
    p.segment(866, 150, "dim_region", "nom_region", "Région", "Region")
    p.segment(1022, 132, "dim_date", "nom_mois", "Mois", "Mois")
    p.effacer_filtres()

    p.ajouter("lineChart", 16, 126, 618, 286,
              {"Category": [col("dim_temps", "heure_decimale", "Heure")],
               "Series": [col("dim_type_client", "segment", "Segment")], "Y": [mes("Indice de charge")]},
              titre="=Titre pointe",
              objets={"dataPoint": couleurs_series("dim_type_client", "segment", SEGMENTS),
                      "lineStyles": props(strokeWidth=lit(3)),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False), axisType=lit("Scalar")),
                      # ligne de référence : 1 = charge moyenne du segment
                      "y1AxisReferenceLine": [{"properties": {"show": lit(True), "value": lit(1),
                                                              "lineColor": couleur(NEUTRE), "style": lit("dashed")},
                                               "selector": {"id": "1"}}]},
              tri=(col("dim_temps", "heure_decimale"), "Ascending"))

    p.ajouter("hundredPercentStackedColumnChart", 646, 126, 618, 286,
              {"Category": [col("dim_type_client", "segment", "Segment")],
               "Series": [col("dim_temps", "tranche", "Tranche")], "Y": [mes("Profil MWh", "MWh")]},
              titre="=Titre tranches", infobulle="t_segment",
              objets={"dataPoint": couleurs_series("dim_temps", "tranche", TRANCHES),
                      "labels": props(show=lit(True), fontSize=lit(8)),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False))})

    p.ajouter("scatterChart", 16, 420, 420, 292,
              {"Category": [col("meteo_conso", "date_complete", "Jour")],
               "Series": [col("dim_region", "nom_region", "Région")],
               "X": [mes("Température moyenne", "Température (°C)")],
               "Y": [mes("kWh par client et jour", "kWh / jour")]},
              titre="=Titre météo",
              objets={"categoryAxis": props(showAxisTitle=lit(True)), "valueAxis": props(showAxisTitle=lit(True))},
              filtres=[filtre("dim_type_client", "segment", ["Ménage"])])

    barres_saidi = p.ajouter(
        "barChart", 444, 420, 340, 292,
        {"Category": [col("dim_zone", "quartier", "Zone")], "Y": [mes("SAIDI", "SAIDI (min)")]},
        titre="=Titre SAIDI", infobulle="t_zone",
        objets={"dataPoint": [{"properties": {"fill": degrade(mes("SAIDI"), "#F2B5B5", "#8E1B1B")},
                               "selector": {"data": TOUTES_LES_LIGNES}}],
                "labels": props(show=lit(True), fontSize=lit(8), labelDisplayUnits=lit(1)),
                "valueAxis": props(show=lit(False)), "categoryAxis": props(showAxisTitle=lit(False))},
        tri=(mes("SAIDI"), "Descending"))

    p.ajouter("tableEx", 792, 420, 472, 292,
              {"Values": [col("dim_zone", "quartier", "Zone"), mes("Nb clients", "Clients"),
                          mes("Nb coupures", "Coupures"), mes("Durée moyenne coupure min", "Durée (min)"),
                          mes("SAIDI", "SAIDI"), mes("SAIFI", "SAIFI")]},
              titre="Classement des zones (survoler une ligne pour le détail)", infobulle="t_zone",
              objets={"grid": props(textSize=lit(8), rowPadding=lit(1)), "total": props(totals=lit(False)),
                      "columnFormatting": [barres("_Mesures.SAIDI", "#EFA3A3"),
                                           barres("_Mesures.SAIFI", "#F6D29B")]},
              tri=(mes("SAIDI"), "Descending"))
    # Le segment ne doit pas sembler changer le classement des coupures
    p.interactions.append({"source": "p2_tactique_v02", "target": barres_saidi, "type": "NoFilter"})
    return p


def page_operationnelle():
    p = Page("p3_operationnelle", "3. Opérationnelle")
    p.entete("Vue opérationnelle · Contrôle des pertes", "Message opérationnel")
    p.navigation()
    p.segment(444, 416, "suspects", "categorie", "Catégorie", "Categorie", boutons=True)
    p.segment(866, 150, "dim_region", "nom_region", "Région", "Region")
    p.segment(1022, 132, "dim_zone", "quartier", "Zone", "Zone")
    p.effacer_filtres()
    p.carte(16, 126, 250, 92, "Fraudes probables", "Fraudes probables", couleur_fixe=ROUGE)
    p.carte(16, 226, 250, 92, "Pannes déclarées", "Pannes déclarées", couleur_fixe=ORANGE)
    p.carte(16, 326, 250, 108, "Taux suspects %", "Taux de compteurs suspects",
            "Sous-titre Suspects", "Couleur Suspects")
    p.ajouter("barChart", 16, 442, 250, 270,
              {"Category": [col("dim_zone", "quartier", "Zone")],
               "Y": [mes("Fraudes probables", "Fraude"), mes("Pannes déclarées", "Panne")]},
              titre="Suspects par zone", infobulle="t_zone",
              objets={"dataPoint": couleurs_mesures(**{"Fraudes probables": ROUGE, "Pannes déclarées": ORANGE}),
                      "valueAxis": props(show=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False), maxMarginFactor=lit(45), fontSize=lit(8))},
              tri=(mes("Fraudes probables"), "Descending"))

    p.ajouter("tableEx", 274, 126, 990, 308,
              {"Values": [col("suspects", "id_compteur", "Compteur"), col("suspects", "nom_client", "Client"),
                          col("suspects", "segment", "Segment"), col("suspects", "quartier", "Zone"),
                          col("suspects", "premiere_detection", "1re détection"),
                          col("suspects", "baisse_pct", "Baisse %"),
                          col("suspects", "nb_semaines_alerte", "Semaines en alerte"),
                          col("suspects", "categorie", "Catégorie")]},
              titre="=Titre suspects",
              objets={"total": props(totals=lit(False)), "grid": props(textSize=lit(9), rowPadding=lit(1)),
                      # plus la baisse est forte, plus la cellule est rouge
                      "values": [{"properties": {"backColor": degrade(col("suspects", "baisse_pct"),
                                                                      "#FFF1F1", "#F29A9A")},
                                  "selector": {"data": TOUTES_LES_LIGNES, "metadata": "Suspects.baisse_pct"}}]},
              tri=[(col("suspects", "categorie"), "Ascending"), (col("suspects", "baisse_pct"), "Descending")])

    p.ajouter("lineChart", 274, 442, 486, 270,
              {"Category": [col("courbe_suspects", "debut_semaine", "Semaine")], "Y": [mes("kWh suspects", "kWh")]},
              titre="=Titre hebdo", filtres=[filtre("courbe_suspects", "semaine_complete", [True])],
              objets={"dataPoint": props(fill=couleur(ROUGE)), "lineStyles": props(strokeWidth=lit(3)),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False))},
              tri=(col("courbe_suspects", "debut_semaine"), "Ascending"))

    p.ajouter("lineChart", 768, 442, 496, 270,
              {"Category": [col("courbe_suspects", "heure_decimale", "Heure")],
               "Series": [col("courbe_suspects", "periode", "Période")],
               "Y": [mes("kWh moyen 30 min", "kWh / 30 min")]},
              titre="=Titre courbe",
              objets={"dataPoint": couleurs_series("courbe_suspects", "periode", PERIODES),
                      "lineStyles": props(strokeWidth=lit(3)),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False), axisType=lit("Scalar"))},
              filtres=[filtre("courbe_suspects", "periode", list(PERIODES))],
              tri=(col("courbe_suspects", "heure_decimale"), "Ascending"))
    return p


def page_detail():
    """Page de drill-through : on y arrive par un clic droit sur un compteur."""
    p = Page("p4_detail", "Détail compteur")
    p.entete("Détail d'un compteur suspect", "Message détail")
    p.ajouter("actionButton", 16, 74, 140, 40,
              objets={"text": [{"properties": {"show": lit(True)}},
                               {"properties": {"text": lit("← Retour"), "fontSize": lit(10)},
                                "selector": {"id": "default"}}],
                      "icon": [{"properties": {"show": lit(False)}, "selector": {"id": "default"}}]},
              conteneur={"visualLink": props(show=lit(True), type=lit("Back"))}, alt="Revenir à la liste")
    p.ajouter("tableEx", 16, 126, 760, 100,
              {"Values": [col("suspects", "id_compteur", "Compteur"), col("suspects", "nom_client", "Client"),
                          col("suspects", "segment", "Segment"), col("suspects", "quartier", "Zone"),
                          col("suspects", "premiere_detection", "1re détection"),
                          col("suspects", "baisse_pct", "Baisse %"), col("suspects", "categorie", "Catégorie")]},
              titre="Fiche du compteur", objets={"total": props(totals=lit(False)), "grid": props(textSize=lit(8))})
    p.ajouter("tableEx", 784, 126, 480, 100,
              {"Values": [col("historique_compteur", "statut", "Statut"),
                          col("historique_compteur", "motif_changement", "Motif"),
                          col("historique_compteur", "date_debut", "Du"),
                          col("historique_compteur", "date_fin", "Au")]},
              titre="Historique des statuts (SCD 2)",
              objets={"total": props(totals=lit(False)), "grid": props(textSize=lit(8))},
              tri=(col("historique_compteur", "date_debut"), "Ascending"))
    p.ajouter("lineChart", 16, 234, 1248, 236,
              {"Category": [col("courbe_suspects", "debut_semaine", "Semaine"),
                            {**col("courbe_suspects", "date_complete", "Jour"), "active": False},
                            {**col("courbe_suspects", "heure_libelle", "Demi-heure"), "active": False}],
               "Y": [mes("kWh suspects", "kWh")]},
              titre="Consommation : utiliser les flèches pour descendre semaine > jour > demi-heure",
              objets={"dataPoint": props(fill=couleur(ROUGE)), "lineStyles": props(strokeWidth=lit(2)),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False))},
              tri=(col("courbe_suspects", "debut_semaine"), "Ascending"))
    p.ajouter("lineChart", 16, 478, 1248, 234,
              {"Category": [col("courbe_suspects", "heure_libelle", "Heure")],
               "Series": [col("courbe_suspects", "periode", "Période")],
               "Y": [mes("kWh moyen 30 min", "kWh / 30 min")]},
              titre="=Titre courbe",
              objets={"dataPoint": couleurs_series("courbe_suspects", "periode", PERIODES),
                      "lineStyles": props(strokeWidth=lit(3)),
                      "valueAxis": props(showAxisTitle=lit(False)),
                      "categoryAxis": props(showAxisTitle=lit(False), preferredCategoryWidth=lit(8))},
              filtres=[filtre("courbe_suspects", "periode", list(PERIODES))],
              tri=(col("courbe_suspects", "heure_libelle"), "Ascending"))
    p.extra = {
        "visibility": "HiddenInViewMode",
        "filterConfig": {"filters": [{"name": "f_drill", "field": col("suspects", "id_compteur")["field"],
                                      "type": "Categorical", "howCreated": "Drillthrough"}]},
        "pageBinding": {"name": "PodDetailCompteur", "type": "Drillthrough",
                        "parameters": [{"name": "ParamCompteur", "boundFilter": "f_drill"}]}}
    return p


def page_controle():
    """Preuve que le modèle Power BI et l'entrepôt donnent les mêmes chiffres (capture E6)."""
    p = Page("p5_controle", "Contrôle DAX = SQL")
    p.entete("Contrôle : Power BI reproduit-il l'entrepôt ?", "Indicateurs conformes")
    p.ajouter("tableEx", 140, 100, 1000, 340,
              {"Values": [col("kpi_objectifs", "libelle", "Indicateur"), col("kpi_objectifs", "unite", "Unité"),
                          mes("Valeur KPI", "Power BI (DAX)"), mes("Valeur entrepôt (SQL)", "Entrepôt (SQL)"),
                          mes("Écart DAX - SQL", "Écart")]},
              titre="Les 8 indicateurs calculés deux fois, par deux moteurs différents",
              objets={"total": props(totals=lit(False)), "grid": props(textSize=lit(11), rowPadding=lit(4))},
              tri=(col("kpi_objectifs", "libelle"), "Ascending"))
    p.carte(440, 460, 400, 120, "Écart contrôle CA %", "Écart de CA recalculé via Dim_Tarif (SCD 2)",
            couleur_fixe=VERT)
    p.extra = {"visibility": "HiddenInViewMode"}
    return p


def infobulle(cle, titre, mesure_titre, indicateurs):
    """Petite page affichée au survol d'un point, d'une barre ou d'une ligne."""
    p = Page(cle, titre, 360, 220)
    p.ajouter("card", 4, 4, 352, 44, {"Values": [mes(mesure_titre)]},
              objets={"labels": props(fontSize=lit(12), color=couleur(BLEU)),
                      "categoryLabels": props(show=lit(False))},
              conteneur={"border": props(show=lit(False))})
    for i, (mesure, libelle) in enumerate(indicateurs):
        p.ajouter("card", 4 + (i % 3) * 119, 52 + (i // 3) * 82, 114, 78, {"Values": [mes(mesure)]},
                  titre=libelle,
                  objets={"labels": props(fontSize=lit(16), labelDisplayUnits=lit(1)),
                          "categoryLabels": props(show=lit(False))},
                  conteneur={"padding": props(top=lit(4), bottom=lit(2), left=lit(4), right=lit(4))})
    p.extra = {"type": "Tooltip", "visibility": "HiddenInViewMode", "displayOption": "ActualSize",
               "pageBinding": {"name": "Pod_" + cle, "type": "Tooltip"}}
    return p


# ===========================================================================
# 4. FONDS DE PAGE, THÈME ET ASSEMBLAGE
# ===========================================================================
def fond_svg(accent):
    """Fond 1280 x 720 : bandeau bleu nuit, liseré à la couleur de la vue, barre des filtres."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">
  <defs>
    <linearGradient id="nuit" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{NUIT}"/><stop offset="1" stop-color="#1F4E79"/>
    </linearGradient>
    <linearGradient id="page" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#EEF2F7"/><stop offset="1" stop-color="#F7F9FB"/>
    </linearGradient>
  </defs>
  <rect width="1280" height="720" fill="url(#page)"/>
  <rect width="1280" height="64" fill="url(#nuit)"/>
  <rect y="64" width="1280" height="4" fill="{accent}"/>
  <!-- éclair : rappel du réseau électrique -->
  <circle cx="1240" cy="32" r="20" fill="#FFFFFF" fill-opacity="0.10"/>
  <path d="M1244 18 L1231 35 L1239 35 L1235 47 L1249 29 L1241 29 Z" fill="#F2A541"/>
  <circle cx="1160" cy="-20" r="90" fill="#FFFFFF" fill-opacity="0.04"/>
</svg>
"""


# une couleur de liseré par vue : on sait toujours sur quel niveau de décision on se trouve
FONDS = {"p1_strategique": "#4BA3C7", "p2_tactique": "#E8833A", "p3_operationnelle": "#D64545",
         "p4_detail": "#D64545", "p5_controle": "#2E9E6B"}


# ===========================================================================
# (suite)
# ===========================================================================
def theme():
    """Thème du projet, avec des marges adaptées aux petits visuels."""
    t = json.loads(json.dumps(THEME))
    t["name"] = "SmartGrid"
    base = t["visualStyles"]["*"]["*"]
    base["padding"] = [{"top": 6, "bottom": 6, "left": 8, "right": 8}]
    base["title"][0]["fontSize"] = 11
    base["dropShadow"] = [{"show": True, "preset": "BottomRight", "transparency": 90}]
    return t


def generer_rapport():
    d = RAPPORT / "definition"
    ecrire(RAPPORT / "definition.pbir", {
        "$schema": SCHEMAS + "item/report/definitionProperties/2.0.0/schema.json", "version": "4.0",
        "datasetReference": {"byPath": {"path": "../SmartGrid.SemanticModel"}}})
    ecrire(d / "version.json", {
        "$schema": SCHEMAS + "item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"})
    ecrire(RAPPORT / "StaticResources" / "RegisteredResources" / "SmartGrid.json", theme())
    for cle, accent in FONDS.items():
        ecrire(RAPPORT / "StaticResources" / "RegisteredResources" / f"fond_{cle}.svg", fond_svg(accent))
    ecrire(d / "report.json", {
        "$schema": SCHEMAS + "item/report/definition/report/2.0.0/schema.json",
        "themeCollection": {"customTheme": {"name": "SmartGrid.json", "reportVersionAtImport": "5.62",
                                            "type": "RegisteredResources"}},
        "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources", "items": [
            {"name": "SmartGrid.json", "path": "SmartGrid.json", "type": "CustomTheme"}]
            + [{"name": f"fond_{c}.svg", "path": f"fond_{c}.svg", "type": "Image"} for c in FONDS]}],
        # volet des filtres replié : le rapport se pilote avec les segments visibles
        "objects": {"outspacePane": props(expanded=lit(False))},
        # Toutes les pages analysent 2025 ; la mesure N-1 va elle-même chercher 2024
        "filterConfig": {"filters": [filtre("dim_date", "annee", [2025])]}})
    pages = [page_strategique(), page_tactique(), page_operationnelle(), page_detail(), page_controle(),
             infobulle("t_zone", "Infobulle zone", "Titre infobulle zone", [
                 ("Conso MWh", "Conso MWh"), ("SAIDI", "SAIDI"), ("SAIFI", "SAIFI"),
                 ("Nb coupures", "Coupures"), ("Nb clients", "Clients"), ("Fraudes probables", "Fraudes")]),
             infobulle("t_segment", "Infobulle segment", "Titre infobulle segment", [
                 ("Conso MWh", "Conso MWh"), ("CA M FCFA", "CA M FCFA"), ("Variation %", "vs 2024"),
                 ("Part HC %", "Heures creuses"), ("Facteur de pointe", "Facteur pointe"),
                 ("Nb clients", "Clients réseau")])]
    for p in pages:
        p.ecrire()
    ecrire(d / "pages" / "pages.json", {
        "$schema": SCHEMAS + "item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p.cle for p in pages], "activePageName": pages[0].cle})


def main():
    # On repart d'un dossier propre (le cache de données .pbi est conservé)
    for dossier in (RAPPORT / "definition", MODELE / "definition"):
        shutil.rmtree(dossier, ignore_errors=True)
    generer_modele()
    generer_rapport()
    ecrire(ICI / "SmartGrid.pbip", {
        "$schema": SCHEMAS + "pbip/pbipProperties/1.0.0/schema.json", "version": "1.0",
        "artifacts": [{"report": {"path": "SmartGrid.Report"}}], "settings": {"enableAutoRecovery": True}})
    print(f"Projet genere : {len(TABLES)} tables, {len(RELATIONS)} relations, {len(MESURES)} mesures")


if __name__ == "__main__":
    main()
