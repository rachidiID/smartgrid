#!/usr/bin/env python3
"""
SmartGrid Analytics - Générateur de données simulées (Option B)
================================================================

Simule le parc de compteurs intelligents d'un distributeur d'électricité
au Bénin (Cotonou, Porto-Novo, Abomey-Calavi, Parakou) sur l'année 2025.

Sorties :
  data/csv/   référentiels (sources CSV de l'architecture) :
              regions, zones, types_client, clients, compteurs,
              compteurs_changements (historique de statut -> SCD2),
              tarifs (avec changement de prix au 01/07/2025 -> SCD2),
              meteo (horaire, par commune),
              historique_facturation_2024 (ancien système, mensuel -> N-1)
  data/raw/   flux des compteurs (destinés à Cassandra) :
              mesures_2025-MM.csv.gz (une mesure toutes les 30 min),
              evenements.csv (coupures, retours de tension, alertes)
  data/verite_terrain.json : anomalies injectées (pour évaluer la détection)

Reproductible : graine aléatoire fixe (SEED).
Usage : python data/generer_donnees.py [--compteurs 500]
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

SEED = 2025
ANNEE = 2025
RACINE = Path(__file__).resolve().parent
DIR_CSV = RACINE / "csv"
DIR_RAW = RACINE / "raw"

rng = np.random.default_rng(SEED)
fake = Faker("fr_FR")
Faker.seed(SEED)

# ---------------------------------------------------------------------------
# 1. Géographie : Région -> Commune -> Zone (quartier)
# ---------------------------------------------------------------------------
REGIONS = [
    # code, nom (département), commune principale, climat, poids dans le parc
    ("LIT", "Littoral", "Cotonou", "cotier", 0.45),
    ("OUE", "Ouémé", "Porto-Novo", "cotier", 0.17),
    ("ATL", "Atlantique", "Abomey-Calavi", "cotier", 0.20),
    ("BOR", "Borgou", "Parakou", "soudanien", 0.18),
]

# code_zone, quartier, commune, code_region, lat, lon, coupures/an (fragilité)
ZONES = [
    ("COT-AKP", "Akpakpa", "Cotonou", "LIT", 6.3667, 2.4500, 34),
    ("COT-CAD", "Cadjèhoun", "Cotonou", "LIT", 6.3600, 2.3900, 8),
    ("COT-FID", "Fidjrossè", "Cotonou", "LIT", 6.3550, 2.3700, 18),
    ("COT-GBE", "Gbégamey", "Cotonou", "LIT", 6.3700, 2.4050, 12),
    ("COT-GAN", "Ganhi", "Cotonou", "LIT", 6.3530, 2.4300, 6),
    ("COT-ZOG", "Zogbo", "Cotonou", "LIT", 6.3880, 2.3980, 22),
    ("COT-AGL", "Agla", "Cotonou", "LIT", 6.3850, 2.3750, 26),
    ("COT-HVI", "Haie Vive", "Cotonou", "LIT", 6.3580, 2.3960, 5),
    ("COT-STR", "Sainte-Rita", "Cotonou", "LIT", 6.3760, 2.4200, 14),
    ("COT-VED", "Vèdoko", "Cotonou", "LIT", 6.3820, 2.4080, 16),
    ("PNO-OUA", "Ouando", "Porto-Novo", "OUE", 6.5050, 2.6150, 20),
    ("PNO-TOK", "Tokpota", "Porto-Novo", "OUE", 6.4900, 2.6250, 15),
    ("PNO-HOU", "Houinmè", "Porto-Novo", "OUE", 6.4850, 2.6050, 12),
    ("PNO-DJA", "Djassin", "Porto-Novo", "OUE", 6.4980, 2.6400, 31),
    ("PNO-ATT", "Attakè", "Porto-Novo", "OUE", 6.4750, 2.6350, 10),
    ("ABC-GOD", "Godomey", "Abomey-Calavi", "ATL", 6.3950, 2.3400, 24),
    ("ABC-AKA", "Akassato", "Abomey-Calavi", "ATL", 6.5000, 2.3650, 36),
    ("ABC-TOG", "Togba", "Abomey-Calavi", "ATL", 6.4700, 2.3300, 28),
    ("ABC-ZOP", "Zopah (Calavi-Centre)", "Abomey-Calavi", "ATL", 6.4480, 2.3560, 11),
    ("ABC-COC", "Cocotomey", "Abomey-Calavi", "ATL", 6.4100, 2.3150, 19),
    ("PAR-BAN", "Banikanni", "Parakou", "BOR", 9.3500, 2.6200, 21),
    ("PAR-ZON", "Zongo", "Parakou", "BOR", 9.3400, 2.6350, 17),
    ("PAR-TIT", "Titirou", "Parakou", "BOR", 9.3300, 2.6000, 13),
    ("PAR-ALB", "Albarika", "Parakou", "BOR", 9.3450, 2.6100, 9),
    ("PAR-LAD", "Ladjifarani", "Parakou", "BOR", 9.3200, 2.6450, 38),
]

# ---------------------------------------------------------------------------
# 2. Segments de clientèle et tarifs (FCFA / kWh)
# ---------------------------------------------------------------------------
TYPES_CLIENT = [
    # code, libellé, part du parc, kWh/jour moyen, sigma lognormale, code tarif,
    # sensibilité à la chaleur (part de clim), bruit demi-horaire, kVA min/max
    ("MEN", "Ménage", 0.70, 5.5, 0.55, "BT-DOM", 0.045, 0.30, (3, 9)),
    ("COM", "Commerce", 0.18, 28.0, 0.60, "BT-PRO", 0.055, 0.20, (6, 36)),
    ("ADM", "Administration", 0.07, 85.0, 0.50, "BT-ADM", 0.060, 0.15, (36, 100)),
    ("IND", "Industrie", 0.05, 650.0, 0.70, "MT-IND", 0.015, 0.08, (100, 630)),
]

TARIFS = [
    # code, libellé, segment, prix HP, prix HC, date d'effet
    ("BT-DOM", "Basse tension domestique", "MEN", 115.0, 95.0, "2025-01-01"),
    ("BT-PRO", "Basse tension professionnelle", "COM", 130.0, 105.0, "2025-01-01"),
    ("BT-ADM", "Basse tension administration", "ADM", 125.0, 110.0, "2025-01-01"),
    ("MT-IND", "Moyenne tension industrielle", "IND", 105.0, 85.0, "2025-01-01"),
    # Révision tarifaire au 1er juillet 2025 (déclenche le SCD type 2)
    ("BT-DOM", "Basse tension domestique", "MEN", 121.0, 98.0, "2025-07-01"),
    ("BT-PRO", "Basse tension professionnelle", "COM", 137.0, 107.0, "2025-07-01"),
    ("BT-ADM", "Basse tension administration", "ADM", 131.0, 113.0, "2025-07-01"),
    ("MT-IND", "Moyenne tension industrielle", "IND", 110.0, 86.0, "2025-07-01"),
]

# Profils de charge horaires (24 valeurs, normalisés plus loin à une moyenne de 1)
PROFILS = {
    "MEN": {
        "ouvre": [.55, .5, .48, .47, .5, .7, 1.2, 1.3, .9, .7, .65, .7,
                  .8, .8, .7, .7, .8, 1.1, 1.7, 2.3, 2.4, 2.1, 1.5, .9],
        "repos": [.6, .55, .5, .5, .5, .6, .8, 1.0, 1.1, 1.1, 1.0, 1.1,
                  1.2, 1.2, 1.1, 1.0, 1.0, 1.2, 1.7, 2.2, 2.3, 2.0, 1.4, .9],
    },
    "COM": {
        "ouvre": [.3, .3, .3, .3, .3, .35, .5, 1.0, 1.4, 1.5, 1.6, 1.7,
                  1.8, 1.8, 1.7, 1.6, 1.5, 1.5, 1.4, 1.2, 1.0, .6, .4, .3],
        "repos": [.3, .3, .3, .3, .3, .3, .4, .6, .8, .9, 1.0, 1.0,
                  1.0, 1.0, .9, .9, .9, .9, .8, .7, .6, .4, .3, .3],
    },
    "ADM": {
        "ouvre": [.25, .25, .25, .25, .25, .3, .5, 1.2, 2.0, 2.3, 2.4, 2.4,
                  2.2, 2.3, 2.4, 2.3, 1.8, 1.0, .5, .35, .3, .3, .25, .25],
        "repos": [.25] * 24,
    },
    "IND": {
        "ouvre": [.8, .8, .78, .78, .8, .9, 1.1, 1.2, 1.2, 1.2, 1.2, 1.2,
                  1.15, 1.2, 1.2, 1.2, 1.2, 1.15, 1.1, 1.05, 1.0, .95, .9, .85],
        "repos": [.7, .7, .7, .7, .7, .7, .75, .8, .8, .8, .8, .8,
                  .8, .8, .8, .8, .8, .8, .78, .75, .75, .72, .7, .7],
    },
}

# Jours fériés du Bénin en 2025 (fêtes mobiles musulmanes : dates approximatives)
FERIES_2025 = {
    date(2025, 1, 1): "Jour de l'an",
    date(2025, 1, 10): "Fête du Vodoun",
    date(2025, 3, 31): "Ramadan (Aïd el-Fitr)",
    date(2025, 4, 21): "Lundi de Pâques",
    date(2025, 5, 1): "Fête du Travail",
    date(2025, 5, 29): "Ascension",
    date(2025, 6, 6): "Tabaski (Aïd el-Kébir)",
    date(2025, 6, 9): "Lundi de Pentecôte",
    date(2025, 8, 1): "Fête de l'Indépendance",
    date(2025, 8, 15): "Assomption",
    date(2025, 9, 4): "Maouloud",
    date(2025, 11, 1): "Toussaint",
    date(2025, 12, 25): "Noël",
}

# ---------------------------------------------------------------------------
# 3. Climat (moyennes mensuelles) - côte guinéenne vs zone soudanienne
# ---------------------------------------------------------------------------
CLIMAT = {
    "cotier": {
        "tmoy": [27.5, 28.5, 29.0, 28.8, 28.0, 26.8, 26.0, 25.8, 26.3, 27.0, 27.8, 27.5],
        "ampl": [6.5, 6.5, 6.0, 6.0, 5.5, 5.0, 4.5, 4.5, 5.0, 5.5, 6.0, 6.5],
        "hum": [78, 78, 79, 81, 83, 87, 87, 85, 85, 84, 81, 79],
        "pluie": [15, 35, 80, 120, 190, 340, 120, 40, 80, 140, 50, 15],
    },
    "soudanien": {
        "tmoy": [26.0, 28.5, 30.5, 30.0, 28.5, 26.5, 25.5, 25.0, 25.5, 26.5, 26.5, 25.5],
        "ampl": [13.0, 13.0, 12.0, 10.0, 8.5, 7.5, 6.5, 6.0, 6.5, 8.0, 11.0, 13.0],
        "hum": [32, 33, 45, 62, 74, 80, 84, 86, 84, 76, 55, 38],
        "pluie": [3, 10, 30, 70, 120, 160, 190, 220, 210, 80, 10, 3],
    },
}

NOMS = ["Adjovi", "Agossou", "Ahouandjinou", "Akpovi", "Amoussou", "Assogba",
        "Dossou", "Gbaguidi", "Houngbo", "Hounkpatin", "Kpadonou", "Sossou",
        "Tossou", "Zinsou", "Adéchian", "Bio", "Orou", "Gounou", "Sabi", "Yarou",
        "Alladé", "Fagla", "Kiki", "Lokossou", "Mensah", "Akakpo", "Dansou",
        "Quenum", "Glèlè", "Avocè", "Hounsou", "Ahyi", "Djossou", "Gnonlonfoun",
        "Sanni", "Chabi", "Worou", "Imorou", "Kora", "Bello", "Soglo", "Tchibozo"]
PRENOMS = ["Koffi", "Kossi", "Comlan", "Sèna", "Afi", "Akouavi", "Mahugnon",
           "Fifamè", "Bernadette", "Moussa", "Aïcha", "Fatoumata", "Sika",
           "Dodji", "Yao", "Codjo", "Rodrigue", "Gildas", "Ulrich", "Romaric",
           "Prudence", "Sylvie", "Espérance", "Ibrahim", "Rachidatou", "Bio",
           "Gisèle", "Arnaud", "Fernand", "Nadège", "Hervé", "Mariam", "Adjoa"]
COMMERCES = ["Boutique", "Pharmacie", "Supermarché", "Maquis", "Quincaillerie",
             "Boulangerie", "Salon de coiffure", "Cyber café", "Restaurant",
             "Atelier de couture", "Station-service", "Hôtel", "Clinique"]
ADMINS = ["Mairie", "Lycée", "CEG", "Centre de santé", "Commissariat",
          "Direction départementale", "Tribunal", "Université (antenne)",
          "Préfecture", "Bureau de poste"]
INDUSTRIES = ["Brasserie", "Huilerie", "Usine d'égrenage", "Cimenterie",
              "Imprimerie", "Usine de jus", "Savonnerie", "Fabrique de glace",
              "Scierie", "Usine textile", "Laiterie", "Briqueterie"]
MODELES = [("Itron ACE6000", 0.25), ("Landis+Gyr E450", 0.25),
           ("Hexing HXE310", 0.30), ("Kaifa MA110P", 0.20)]


# ---------------------------------------------------------------------------
def profil_48(code_type: str, cle: str) -> np.ndarray:
    """Passe d'un profil horaire (24) à un profil demi-horaire (48), moyenne 1."""
    h = np.array(PROFILS[code_type][cle], dtype=float)
    x = np.arange(48) / 2.0
    p = np.interp(x, np.arange(25), np.append(h, h[0]))
    return p / p.mean()


def generer_referentiels(n_compteurs: int):
    """Régions, zones, types, tarifs, clients, compteurs."""
    df_regions = pd.DataFrame(
        [(c, n, ch, cl) for c, n, ch, cl, _ in REGIONS],
        columns=["code_region", "nom_region", "chef_lieu", "climat"])
    df_zones = pd.DataFrame(ZONES, columns=[
        "code_zone", "quartier", "commune", "code_region", "latitude",
        "longitude", "coupures_par_an"])
    df_types = pd.DataFrame(
        [(c, l, t, kva[0], kva[1]) for c, l, _, _, _, t, _, _, kva in TYPES_CLIENT],
        columns=["code_type", "libelle", "code_tarif", "kva_min", "kva_max"])
    df_tarifs = pd.DataFrame(TARIFS, columns=[
        "code_tarif", "libelle", "code_type", "prix_kwh_hp", "prix_kwh_hc", "date_effet"])

    # Répartition des compteurs par région puis par zone
    poids_reg = np.array([r[4] for r in REGIONS])
    reg_choisie = rng.choice([r[0] for r in REGIONS], size=n_compteurs, p=poids_reg)
    zones_par_reg = {r[0]: [z for z in ZONES if z[3] == r[0]] for r in REGIONS}

    clients, compteurs = [], []
    p_types = np.array([t[2] for t in TYPES_CLIENT])
    for i in range(n_compteurs):
        reg = reg_choisie[i]
        zone = zones_par_reg[reg][rng.integers(len(zones_par_reg[reg]))]
        t = TYPES_CLIENT[rng.choice(len(TYPES_CLIENT), p=p_types)]
        code_type = t[0]
        if code_type == "MEN":
            nom = f"{rng.choice(NOMS)} {rng.choice(PRENOMS)}"
        elif code_type == "COM":
            nom = f"{rng.choice(COMMERCES)} {rng.choice(NOMS)}"
        elif code_type == "ADM":
            nom = f"{rng.choice(ADMINS)} de {zone[1]}"
        else:
            nom = f"{rng.choice(INDUSTRIES)} {fake.last_name()} & Fils"
        # Consommation de référence (kWh/jour) : lognormale autour de la moyenne
        mu = math.log(t[3]) - t[4] ** 2 / 2
        kwh_jour = float(rng.lognormal(mu, t[4]))
        kva = int(rng.integers(t[8][0], t[8][1] + 1))
        id_client = f"CLI{i + 1:05d}"
        id_compteur = f"CPT{i + 1:05d}"
        date_sous = fake.date_between(date(2012, 1, 1), date(2024, 6, 30))
        clients.append({
            "id_client": id_client, "nom_client": nom, "code_type": code_type,
            "code_zone": zone[0], "adresse": f"{fake.street_name()}, {zone[1]}, {zone[2]}",
            "telephone": f"+229 01 {rng.integers(40, 99)} {rng.integers(10, 99)} "
                         f"{rng.integers(10, 99)} {rng.integers(10, 99)}",
            "date_souscription": date_sous.isoformat(), "puissance_kva": kva,
            "code_tarif": t[5],
        })
        modele = MODELES[rng.choice(len(MODELES), p=[m[1] for m in MODELES])][0]
        date_pose = max(date_sous, fake.date_between(date(2018, 1, 1), date(2024, 12, 15)))
        compteurs.append({
            "id_compteur": id_compteur, "id_client": id_client, "modele": modele,
            "date_pose": date_pose.isoformat(), "statut": "actif",
            "_kwh_jour": kwh_jour, "_type": code_type, "_zone": zone[0], "_reg": reg,
            "_kva": kva,
        })
    return df_regions, df_zones, df_types, df_tarifs, pd.DataFrame(clients), pd.DataFrame(compteurs)


def generer_meteo(jours: pd.DatetimeIndex) -> pd.DataFrame:
    """Météo horaire par commune (station) : température, humidité, pluie."""
    lignes = []
    for code_reg, _, commune, climat, _ in REGIONS:
        c = CLIMAT[climat]
        n = len(jours)
        # Anomalie journalière persistante (AR(1)) -> vagues de chaleur / fraîcheur
        anom = np.zeros(n)
        for d in range(1, n):
            anom[d] = 0.75 * anom[d - 1] + rng.normal(0, 0.9)
        doy = np.arange(n)
        mois = jours.month.values - 1
        # Interpolation douce des moyennes mensuelles (évite les marches)
        def lisse(vals):
            v = np.array(vals, dtype=float)
            centres = np.array([15 + 30.4 * m for m in range(12)])
            return np.interp(doy, np.concatenate([centres - 365, centres, centres + 365]),
                             np.tile(v, 3))
        tmoy, ampl, hum = lisse(c["tmoy"]), lisse(c["ampl"]), lisse(c["hum"])
        pluie_mois = np.array(c["pluie"])[mois]
        p_pluie = np.clip(pluie_mois / 300.0, 0.01, 0.75)      # proba jour de pluie
        jour_pluie = rng.random(n) < p_pluie
        for d in range(n):
            heures = np.arange(24)
            cycle = np.cos((heures - 14) / 24 * 2 * np.pi)       # max à 14h
            t = tmoy[d] + anom[d] + ampl[d] / 2 * cycle
            h = hum[d] - 18 * cycle * (0.6 if climat == "cotier" else 1.0)
            precip = np.zeros(24)
            if jour_pluie[d]:
                h0 = int(rng.choice([2, 4, 15, 16, 17, 18, 21, 23]))
                duree = int(rng.integers(1, 5))
                intensite = rng.gamma(1.5, pluie_mois[d] / 40 + 1)
                idx = (h0 + np.arange(duree)) % 24
                precip[idx] = np.round(intensite * rng.random(duree) + 0.2, 1)
                t[idx] -= rng.uniform(2, 4)
                h[idx] = np.minimum(98, h[idx] + 12)
            for hr in range(24):
                lignes.append((commune, code_reg, jours[d].date().isoformat(), hr,
                               round(float(t[hr]), 1),
                               int(np.clip(round(h[hr] + rng.normal(0, 3)), 10, 100)),
                               float(precip[hr])))
    return pd.DataFrame(lignes, columns=["commune", "code_region", "date", "heure",
                                         "temperature", "humidite", "precipitations_mm"])


def generer_coupures(jours: pd.DatetimeIndex, df_cpt: pd.DataFrame, meteo: pd.DataFrame):
    """Coupures par zone : processus de Poisson, plus fréquentes le soir ;
    durée lognormale (médiane 50 min). La cause est tirée au hasard : elle n'est
    liée ni à la météo ni à l'état du réseau (voir les limites du rapport)."""
    debut_annee = datetime(ANNEE, 1, 1)
    pluie_jour = (meteo.groupby(["code_region", "date"])["precipitations_mm"].sum() > 2)
    events, k = [], 0
    poids_heure = np.array([1, .8, .6, .5, .5, .6, .8, 1, 1, 1, 1, 1.1,
                            1.2, 1.2, 1.2, 1.3, 1.5, 1.8, 2.4, 2.8, 2.6, 2.0, 1.5, 1.2])
    poids_heure /= poids_heure.sum()
    for code_zone, quartier, commune, code_reg, *_ , lam in ZONES:
        cpts_zone = df_cpt[df_cpt["_zone"] == code_zone]["id_compteur"].to_numpy()
        if len(cpts_zone) == 0:
            continue
        n_evt = rng.poisson(lam)
        for _ in range(n_evt):
            # Tentative de biais vers les jours de pluie : effet quasi nul en pratique
            # (12 coupures sur 455 un jour de pluie), à ne pas présenter comme une loi.
            j = rng.integers(len(jours))
            if not pluie_jour.get((code_reg, jours[j].date().isoformat()), False) and rng.random() < 0.45:
                j = rng.integers(len(jours))
            h = rng.choice(24, p=poids_heure)
            debut = debut_annee + timedelta(days=int(j), hours=int(h),
                                            minutes=int(rng.integers(0, 60)))
            duree = int(np.clip(rng.lognormal(math.log(50), 0.9), 5, 600))
            fin = debut + timedelta(minutes=duree)
            part = rng.uniform(0.35, 1.0)
            touches = rng.choice(cpts_zone, size=max(1, int(round(part * len(cpts_zone)))),
                                 replace=False)
            cause = rng.choice(["Défaut ligne MT", "Surcharge transformateur",
                                "Intempéries", "Délestage", "Maintenance programmée",
                                "Défaut poste source"], p=[.25, .2, .2, .15, .1, .1])
            k += 1
            events.append({"id_evenement": f"EVT{k:06d}", "type_evenement": "COUPURE",
                           "code_zone": code_zone, "code_region": code_reg,
                           "id_compteur": "", "debut": debut, "fin": fin,
                           "duree_minutes": duree, "nb_clients_impactes": len(touches),
                           "cause": cause, "_compteurs": touches})
    return events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compteurs", type=int, default=500)
    args = ap.parse_args()
    DIR_CSV.mkdir(parents=True, exist_ok=True)
    DIR_RAW.mkdir(parents=True, exist_ok=True)

    print(f"[1/7] Référentiels ({args.compteurs} compteurs)...")
    df_reg, df_zones, df_types, df_tarifs, df_cli, df_cpt = generer_referentiels(args.compteurs)
    n = len(df_cpt)

    jours = pd.date_range(f"{ANNEE}-01-01", f"{ANNEE}-12-31", freq="D")
    nj = len(jours)
    print(f"[2/7] Météo horaire ({nj} jours x 4 communes)...")
    meteo = generer_meteo(jours)

    # Température par (région, jour, demi-heure) pour l'effet climatisation
    temp = {}
    for code_reg, g in meteo.groupby("code_region"):
        t = g["temperature"].to_numpy().reshape(nj, 24)
        temp[code_reg] = np.repeat(t, 2, axis=1)              # (nj, 48)

    print("[3/7] Anomalies : fraudes, pannes, statuts, surconsommations...")
    ids = df_cpt["id_compteur"].to_numpy()
    idx_perm = rng.permutation(n)
    n_fraude, n_panne, n_susp = int(0.04 * n), max(3, int(0.015 * n)), max(3, int(0.02 * n))
    idx_fraude = idx_perm[:n_fraude]
    idx_panne = idx_perm[n_fraude:n_fraude + n_panne]
    idx_susp = idx_perm[n_fraude + n_panne:n_fraude + n_panne + n_susp]
    idx_maint = idx_perm[n_fraude + n_panne + n_susp:n_fraude + n_panne + n_susp + int(0.04 * n)]
    idx_surconso = rng.choice(n, size=int(0.05 * n), replace=False)

    verite = {"fraudes": [], "pannes": [], "suspensions": [], "maintenances": [],
              "surconsommations": []}
    changements = []                                           # historique de statut (SCD2)
    facteur = np.ones((n, nj))                                 # multiplicateur journalier
    for i in idx_fraude:                                       # fraude : contournement durable
        j0 = int(rng.integers(60, 300))
        f = float(rng.uniform(0.08, 0.22))
        facteur[i, j0:] *= f
        verite["fraudes"].append({"id_compteur": ids[i], "debut": jours[j0].date().isoformat(),
                                  "facteur": round(f, 3)})
    for i in idx_panne:                                        # panne : compteur bloqué à 0
        j0 = int(rng.integers(20, 320)); d = int(rng.integers(6, 30))
        facteur[i, j0:j0 + d] = 0.0
        verite["pannes"].append({"id_compteur": ids[i], "debut": jours[j0].date().isoformat(),
                                 "jours": d})
        changements.append((ids[i], jours[min(j0 + 2, nj - 1)].date(), "actif", "en_panne", "Index figé détecté"))
        if j0 + d < nj:
            changements.append((ids[i], jours[j0 + d].date(), "en_panne", "actif", "Compteur remplacé / réparé"))
    for i in idx_susp:                                         # suspension pour impayés
        j0 = int(rng.integers(30, 330)); d = int(rng.integers(5, 25))
        facteur[i, j0:j0 + d] = 0.0
        verite["suspensions"].append({"id_compteur": ids[i], "debut": jours[j0].date().isoformat(),
                                      "jours": d})
        changements.append((ids[i], jours[j0].date(), "actif", "suspendu", "Impayés"))
        if j0 + d < nj:
            changements.append((ids[i], jours[j0 + d].date(), "suspendu", "actif", "Régularisation"))
    for i in idx_maint:                                        # maintenance (pas d'effet conso)
        j0 = int(rng.integers(10, 340)); d = int(rng.integers(1, 4))
        changements.append((ids[i], jours[j0].date(), "actif", "en_maintenance", "Maintenance préventive"))
        changements.append((ids[i], jours[min(j0 + d, nj - 1)].date(), "en_maintenance", "actif", "Fin de maintenance"))
        verite["maintenances"].append({"id_compteur": ids[i], "debut": jours[j0].date().isoformat()})

    print("[4/7] Coupures réseau...")
    coupures = generer_coupures(jours, df_cpt, meteo)
    cpt_index = {c: i for i, c in enumerate(ids)}
    t0 = datetime(ANNEE, 1, 1)
    masque_coupure = {}                                        # i -> liste (slot_debut, slot_fin)
    for e in coupures:
        s0 = int((e["debut"] - t0).total_seconds() // 1800)
        s1 = int(math.ceil((e["fin"] - t0).total_seconds() / 1800))
        for c in e["_compteurs"]:
            masque_coupure.setdefault(cpt_index[c], []).append((s0, s1, e))

    print("[5/7] Mesures demi-horaires (8,76 M lignes environ), mois par mois...")
    types = df_cpt["_type"].to_numpy()
    regs = df_cpt["_reg"].to_numpy()
    kwh_jour = df_cpt["_kwh_jour"].to_numpy()
    kva = df_cpt["_kva"].to_numpy()
    beta = {t[0]: t[6] for t in TYPES_CLIENT}
    bruit = {t[0]: t[7] for t in TYPES_CLIENT}
    prof = {(t, k): profil_48(t, k) for t in PROFILS for k in ("ouvre", "repos")}
    tension_nom = np.where(types == "IND", 400.0, 230.0)
    est_repos = np.array([(d.weekday() >= 5) or (d.date() in FERIES_2025) for d in jours])
    # Légère croissance de la demande sur l'année (+3 %) et effet Ramadan/fêtes ignorés
    tendance = np.linspace(0.985, 1.015, nj)

    alertes, k_alerte = [], 0
    stats = {"lignes": 0, "manquantes": 0, "aberrantes": 0, "kwh_total": 0.0}
    kwh_mensuel = []                                           # pour l'historique N-1
    for m in range(1, 13):
        jm = np.where(jours.month == m)[0]
        dj = len(jm)
        S = dj * 48
        K = np.empty((n, S), dtype=np.float64)
        for i in range(n):
            t = types[i]
            p = np.stack([prof[(t, "repos")] if est_repos[j] else prof[(t, "ouvre")] for j in jm])
            T = temp[regs[i]][jm]                              # (dj, 48)
            clim = 1 + beta[t] * np.maximum(0, T - 27.0) * (2.0 if t != "IND" else 1.0)
            jour_alea = rng.lognormal(-0.01, 0.12, size=(dj, 1))
            v = (kwh_jour[i] / 48) * p * clim * jour_alea * tendance[jm][:, None] \
                * facteur[i, jm][:, None]
            v *= rng.lognormal(-bruit[t] ** 2 / 2, bruit[t], size=v.shape)
            K[i] = v.ravel()
        # Surconsommations : épisodes de 2 à 6 h à x4-x7 (déclenchent les alertes)
        s_mois0 = int(jm[0]) * 48
        for i in idx_surconso:
            if rng.random() < 0.35:
                s = int(rng.integers(0, S - 12)); L = int(rng.integers(4, 13))
                K[i, s:s + L] *= rng.uniform(4, 7)
                if m == 1 or len(verite["surconsommations"]) < 400:
                    verite["surconsommations"].append(
                        {"id_compteur": ids[i],
                         "debut": (t0 + timedelta(minutes=30 * (s_mois0 + s))).isoformat()})
        # Coupures : consommation et tension nulles
        V = np.repeat(tension_nom[:, None], S, axis=1) + rng.normal(0, 3.0, size=(n, S))
        for i, plages in masque_coupure.items():
            for s0, s1, _ in plages:
                a, b = max(s0 - s_mois0, 0), min(s1 - s_mois0, S)
                if a < b:
                    K[i, a:b] = 0.0
                    V[i, a:b] = 0.0
        # Alertes de surconsommation : demi-heure > 85 % de la puissance souscrite
        seuil = (kva * 0.5 * 0.85)[:, None]
        ii, ss = np.where(K > np.maximum(seuil, 6 * (kwh_jour[:, None] / 48)))
        # On ne garde qu'une alerte par compteur et par épisode (première demi-heure)
        dernier = {}
        for i, s in zip(ii, ss):
            if dernier.get(i, -10) < s - 1:
                k_alerte += 1
                ts = t0 + timedelta(minutes=30 * (s_mois0 + int(s)))
                alertes.append({"id_evenement": f"ALR{k_alerte:06d}",
                                "type_evenement": "ALERTE_SURCONSO",
                                "code_zone": df_cpt.at[i, "_zone"], "code_region": regs[i],
                                "id_compteur": ids[i], "debut": ts,
                                "fin": ts + timedelta(minutes=30), "duree_minutes": 30,
                                "nb_clients_impactes": 1,
                                "cause": f"{K[i, s]:.2f} kWh / 30 min"})
            dernier[i] = s
        # Conso "saine" du mois (hors effet fraude/panne/suspension) pour bâtir N-1
        fm = facteur[:, jm].mean(axis=1)
        kwh_mensuel.append(np.where(fm > 0.3, K.sum(axis=1) / np.maximum(fm, 0.3), np.nan))

        # Construction du DataFrame long
        horo = pd.date_range(jours[jm[0]], periods=S, freq="30min")
        df = pd.DataFrame({
            "id_compteur": np.repeat(ids, S),
            "horodatage": np.tile(horo.strftime("%Y-%m-%d %H:%M:%S"), n),
            "kwh": np.round(K.ravel(), 4),
            "tension": np.round(V.ravel(), 1),
        })
        # Mesures manquantes : 0,3 % isolées + trous de transmission (2 à 12 demi-heures)
        manq = rng.random(len(df)) < 0.003
        for _ in range(int(n * 0.6)):
            st = int(rng.integers(0, len(df) - 12))
            manq[st:st + int(rng.integers(2, 13))] = True
        # Valeurs aberrantes : pics x30-x80 et valeurs négatives (erreurs capteur)
        aber = (~manq) & (rng.random(len(df)) < 0.0002)
        idx_ab = np.where(aber)[0]
        sign = rng.random(len(idx_ab)) < 0.3
        kvals = df["kwh"].to_numpy().copy()
        kvals[idx_ab[~sign]] = np.round(kvals[idx_ab[~sign]] * rng.uniform(30, 80, (~sign).sum()) + 5, 4)
        kvals[idx_ab[sign]] = -np.round(rng.uniform(0.5, 20, sign.sum()), 4)
        df["kwh"] = kvals
        stats["aberrantes"] += int(aber.sum())
        stats["manquantes"] += int(manq.sum())
        df = df[~manq]
        stats["lignes"] += len(df)
        stats["kwh_total"] += float(df["kwh"].clip(lower=0).sum())
        chemin = DIR_RAW / f"mesures_{ANNEE}-{m:02d}.csv.gz"
        df.to_csv(chemin, index=False, compression={"method": "gzip", "compresslevel": 3})
        print(f"      mois {m:02d} : {len(df):>9,} mesures -> {chemin.name}")

    print("[6/7] Événements et historique de facturation 2024...")
    evts = []
    for e in coupures:
        base = {k: v for k, v in e.items() if not k.startswith("_")}
        evts.append(base)
        evts.append({**base, "id_evenement": e["id_evenement"].replace("EVT", "RET"),
                     "type_evenement": "RETOUR_TENSION", "debut": e["fin"],
                     "fin": e["fin"], "duree_minutes": 0, "cause": "Rétablissement"})
    evts.extend(alertes)
    df_evt = pd.DataFrame(evts).sort_values("debut")
    df_evt["debut"] = pd.to_datetime(df_evt["debut"]).dt.strftime("%Y-%m-%d %H:%M:%S")
    df_evt["fin"] = pd.to_datetime(df_evt["fin"]).dt.strftime("%Y-%m-%d %H:%M:%S")
    df_evt.to_csv(DIR_RAW / "evenements.csv", index=False)

    # Historique de facturation 2024 (ancien système, relevé mensuel d'index) :
    # même client, consommation 2025 / (1 + croissance) avec bruit -> permet N vs N-1.
    km_sain = np.stack(kwh_mensuel, axis=1)                    # (n, 12) kWh 2025 "sains"
    moy = np.nanmean(km_sain, axis=1, keepdims=True)
    km_sain = np.where(np.isnan(km_sain), moy, km_sain)        # mois entièrement à 0 -> moyenne
    croissance = rng.normal(0.045, 0.06, size=(n, 1))          # +4,5 % de croissance en moyenne
    k2024 = km_sain / (1 + croissance) * rng.lognormal(0, 0.06, size=km_sain.shape)
    hist = []
    for i in range(n):
        for m in range(12):
            hist.append((df_cpt.at[i, "id_client"], f"2024-{m + 1:02d}", round(float(k2024[i, m]), 2)))
    pd.DataFrame(hist, columns=["id_client", "mois", "kwh_facture"]).to_csv(
        DIR_CSV / "historique_facturation_2024.csv", index=False)

    print("[7/7] Écriture des référentiels CSV...")
    df_reg.to_csv(DIR_CSV / "regions.csv", index=False)
    df_zones.drop(columns=["coupures_par_an"]).to_csv(DIR_CSV / "zones.csv", index=False)
    df_types.to_csv(DIR_CSV / "types_client.csv", index=False)
    df_tarifs.to_csv(DIR_CSV / "tarifs.csv", index=False)
    df_cli.to_csv(DIR_CSV / "clients.csv", index=False)
    df_cpt[[c for c in df_cpt.columns if not c.startswith("_")]].to_csv(
        DIR_CSV / "compteurs.csv", index=False)
    pd.DataFrame(changements, columns=["id_compteur", "date_effet", "ancien_statut",
                                       "nouveau_statut", "motif"]).sort_values(
        ["date_effet", "id_compteur"]).to_csv(DIR_CSV / "compteurs_changements.csv", index=False)
    meteo.to_csv(DIR_CSV / "meteo.csv", index=False)

    verite["stats"] = stats
    verite["nb_coupures"] = len(coupures)
    verite["nb_alertes"] = len(alertes)
    with open(RACINE / "verite_terrain.json", "w", encoding="utf-8") as f:
        json.dump(verite, f, ensure_ascii=False, indent=2, default=str)

    print("\n=== Résumé ===")
    print(f"  compteurs           : {n}")
    print(f"  mesures écrites     : {stats['lignes']:,}")
    print(f"  mesures manquantes  : {stats['manquantes']:,} ({stats['manquantes'] / (stats['lignes'] + stats['manquantes']):.2%})")
    print(f"  valeurs aberrantes  : {stats['aberrantes']:,}")
    print(f"  conso totale        : {stats['kwh_total'] / 1000:,.1f} MWh")
    print(f"  coupures            : {len(coupures)}  |  alertes surconso : {len(alertes)}")
    print(f"  fraudes injectées   : {len(idx_fraude)}  |  pannes : {len(idx_panne)}  |  suspensions : {len(idx_susp)}")
    print(f"  changements statut  : {len(changements)}")


if __name__ == "__main__":
    main()
