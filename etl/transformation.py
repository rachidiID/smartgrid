"""
Étape 2 - TRANSFORMATION (vectorisée NumPy, grille compteurs x demi-heures)
  1. mise sur grille complète (48 demi-heures/jour/compteur) -> repère les manquants
  2. détection des valeurs aberrantes : négatives, pics > 10 x P95 du compteur
  3. interpolation linéaire des trous <= 6 h (manquants + aberrantes corrigées)
  4. enrichissement : id_date, id_temps, HP/HC, clés de substitution
     (compteur SCD2 et tarif SCD2 valides À LA DATE de la mesure), météo, montant
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

import config

log = logging.getLogger("etl.transformation")


@dataclass
class Referentiel:
    """Tables de correspondance clé naturelle -> clé de substitution (lues dans dw)."""
    compteurs: list[str]
    client_de: dict[str, str]                    # id_compteur -> id_client
    client_sk: dict[str, int]                    # id_client -> id_client_sk
    tarif_de: dict[str, str]                     # id_client -> code_tarif
    region_de: dict[str, int]                    # id_client -> id_region
    versions_compteur: pd.DataFrame              # id_compteur, sk_compteur, date_debut, date_fin
    versions_tarif: pd.DataFrame                 # code_tarif, sk_tarif, prix_hp, prix_hc, date_debut, date_fin
    meteo: dict[tuple[int, int, int], int] = field(default_factory=dict)

    @classmethod
    def charger(cls, conn, d0: date, d1: date) -> "Referentiel":
        q = lambda sql, p=None: pd.read_sql_query(sql, conn, params=p)
        cpt = q("SELECT DISTINCT id_compteur, id_client FROM dw.dim_compteur ORDER BY id_compteur")
        cli = q("SELECT c.id_client, c.id_client_sk, c.code_tarif, z.id_region "
                "FROM dw.dim_client c JOIN dw.dim_zone z USING (id_zone)")
        vc = q("SELECT id_compteur, sk_compteur, date_debut, date_fin FROM dw.dim_compteur "
               "WHERE date_fin >= %s AND date_debut <= %s", (d0, d1))
        vt = q("SELECT code_tarif, sk_tarif, prix_kwh_hp::float AS prix_hp, prix_kwh_hc::float AS prix_hc, "
               "date_debut, date_fin FROM dw.dim_tarif WHERE date_fin >= %s AND date_debut <= %s", (d0, d1))
        met = q("SELECT id_region, id_date, heure, id_meteo FROM dw.dim_meteo "
                "WHERE id_date BETWEEN %s AND %s",
                (int(d0.strftime("%Y%m%d")), int(d1.strftime("%Y%m%d"))))
        return cls(
            compteurs=cpt.id_compteur.tolist(),
            client_de=dict(zip(cpt.id_compteur, cpt.id_client)),
            client_sk=dict(zip(cli.id_client, cli.id_client_sk)),
            tarif_de=dict(zip(cli.id_client, cli.code_tarif)),
            region_de=dict(zip(cli.id_client, cli.id_region)),
            versions_compteur=vc, versions_tarif=vt,
            meteo={(int(a), int(b), int(c)): int(d) for a, b, c, d in met.itertuples(index=False)},
        )


def _matrice_versions(versions: pd.DataFrame, cle: str, valeurs: list[str], jours: list[date],
                      colonne: str) -> np.ndarray:
    """Pour chaque clé naturelle et chaque jour, valeur de `colonne` de la version valide
    ce jour-là (logique SCD2 : date_debut <= jour <= date_fin)."""
    pos = {v: i for i, v in enumerate(valeurs)}
    M = np.full((len(valeurs), len(jours)), np.nan)
    j = np.array(jours, dtype="datetime64[D]")
    for r in versions.itertuples(index=False):
        i = pos.get(getattr(r, cle))
        if i is None:
            continue
        ok = (j >= np.datetime64(r.date_debut, "D")) & (j <= np.datetime64(r.date_fin, "D"))
        M[i, ok] = getattr(r, colonne)
    return M


def transformer_mesures(df: pd.DataFrame, d0: date, d1: date, ref: Referentiel):
    jours = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
    nj, S, n = len(jours), len(jours) * 48, len(ref.compteurs)
    stats = {"nb_source": len(df), "slots_attendus": n * S}

    # 1. Grille complète (NaN = mesure manquante)
    pos = {c: i for i, c in enumerate(ref.compteurs)}
    ic = df["id_compteur"].map(pos)
    inconnus = ic.isna().sum()
    if inconnus:
        log.warning("%d mesures de compteurs inconnus du référentiel ignorées", inconnus)
    d = df[ic.notna()]
    ic = ic[ic.notna()].astype(int).to_numpy()
    t = pd.to_datetime(d["horodatage"])
    islot = ((t - pd.Timestamp(d0)) // pd.Timedelta(minutes=30)).astype(int).to_numpy()
    K = np.full((n, S), np.nan)
    K[ic, islot] = d["kwh"].to_numpy(dtype=float)
    stats["kwh_source_brut"] = float(np.nansum(K))
    manquant = np.isnan(K)

    # 2. Valeurs aberrantes
    negatif = K < 0
    with np.errstate(invalid="ignore"):
        Kpos = np.where(K > 0, K, np.nan)
        p95 = np.nanpercentile(Kpos, 95, axis=1, keepdims=True)
        p95 = np.where(np.isnan(p95), 0, p95)
        pic = (K > config.FACTEUR_PIC_P95 * p95) & (K > config.PIC_MIN_KWH)
    aberrant = negatif | pic
    stats.update(nb_manquantes=int(manquant.sum()), nb_negatives=int(negatif.sum()),
                 nb_pics=int(pic.sum()), nb_aberrantes=int(aberrant.sum()))
    K[aberrant] = np.nan
    stats["kwh_source_valide"] = float(np.nansum(K))

    # 3. Interpolation linéaire le long de la série de chaque compteur (trous <= 6 h)
    Ki = pd.DataFrame(K.T).interpolate(method="linear", limit=config.MAX_TROU_INTERPOLATION,
                                       limit_direction="both", axis=0).to_numpy().T
    qualite = np.full((n, S), "M", dtype="<U1")
    qualite[manquant] = "I"
    qualite[aberrant] = "C"
    garde = ~np.isnan(Ki)
    stats["nb_interpolees"] = int((garde & manquant).sum())
    stats["nb_corrigees"] = int((garde & aberrant).sum())
    stats["nb_non_recuperables"] = int((~garde).sum())

    # 4. Enrichissement et clés de substitution
    ids_date = np.array([int(j.strftime("%Y%m%d")) for j in jours])
    slot = np.arange(S)
    id_date = np.broadcast_to(ids_date[slot // 48], (n, S))
    id_temps = np.broadcast_to((slot % 48).astype(np.int16), (n, S))
    heure = (slot % 48) // 2
    hp = np.broadcast_to(np.isin(heure, list(config.HEURES_PLEINES)), (n, S))

    clients = [ref.client_de[c] for c in ref.compteurs]
    sk_client = np.array([ref.client_sk[c] for c in clients])[:, None] * np.ones((1, S), int)

    sk_cpt_j = _matrice_versions(ref.versions_compteur, "id_compteur", ref.compteurs, jours, "sk_compteur")
    sk_cpt = np.repeat(sk_cpt_j, 48, axis=1)

    codes = sorted(ref.versions_tarif.code_tarif.unique())
    ic_t = np.array([codes.index(ref.tarif_de[c]) for c in clients])
    sk_t = _matrice_versions(ref.versions_tarif, "code_tarif", codes, jours, "sk_tarif")[ic_t]
    p_hp = _matrice_versions(ref.versions_tarif, "code_tarif", codes, jours, "prix_hp")[ic_t]
    p_hc = _matrice_versions(ref.versions_tarif, "code_tarif", codes, jours, "prix_hc")[ic_t]
    sk_tarif = np.repeat(sk_t, 48, axis=1)
    prix = np.where(hp, np.repeat(p_hp, 48, axis=1), np.repeat(p_hc, 48, axis=1))

    regions = np.array([ref.region_de[c] for c in clients])
    reg_u = np.unique(regions)
    met = np.full((len(reg_u), nj, 24), -1, dtype=np.int64)
    for a, r in enumerate(reg_u):
        for b, idd in enumerate(ids_date):
            for h in range(24):
                met[a, b, h] = ref.meteo.get((int(r), int(idd), h), -1)
    ir = np.searchsorted(reg_u, regions)
    id_meteo = met[ir][:, slot // 48, heure]

    garde &= ~np.isnan(sk_cpt) & ~np.isnan(sk_tarif)
    kwh = np.round(Ki[garde], 4)
    fait = pd.DataFrame({
        "id_date": id_date[garde],
        "id_temps": id_temps[garde],
        "sk_compteur": sk_cpt[garde].astype(np.int64),
        "id_client_sk": sk_client[garde],
        "sk_tarif": sk_tarif[garde].astype(np.int64),
        "id_meteo": pd.array(np.where(id_meteo[garde] < 0, pd.NA, id_meteo[garde]), dtype="Int64"),
        "kwh": kwh,
        "montant_estime": np.round(kwh * prix[garde], 2),
        "est_heure_pleine": hp[garde],
        "code_qualite": qualite[garde],
    })
    stats["nb_cible"] = len(fait)
    stats["kwh_cible"] = float(fait["kwh"].sum())
    stats["kwh_cible_mesure"] = float(fait.loc[fait.code_qualite == "M", "kwh"].sum())
    compteurs_vides = int((np.isnan(K).all(axis=1)).sum())
    stats["compteurs_sans_mesure"] = compteurs_vides
    return fait, stats


def transformer_coupures(df: pd.DataFrame, zones: dict[str, int], region_zone: dict[str, int],
                         meteo: dict) -> pd.DataFrame:
    if df.empty:
        return df
    d = df.copy()
    hd = pd.to_datetime(d["heure_debut"])
    d["id_date"] = hd.dt.strftime("%Y%m%d").astype(int)
    d["id_temps"] = (hd.dt.hour * 2 + hd.dt.minute // 30).astype(int)
    d["id_zone"] = d["code_zone"].map(zones)
    d["id_meteo"] = [meteo.get((region_zone[z], i, h)) for z, i, h in
                     zip(d.code_zone, d.id_date, hd.dt.hour)]
    d["id_meteo"] = pd.array(d["id_meteo"], dtype="Int64")
    return d[["id_evenement", "id_date", "id_temps", "id_zone", "id_meteo", "heure_debut",
              "heure_fin", "duree_minutes", "nb_clients_impactes", "cause"]]
