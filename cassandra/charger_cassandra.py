#!/usr/bin/env python3
"""
SmartGrid Analytics - Chargement des données opérationnelles dans Cassandra.

Simule le flux d'ingestion des compteurs : lit data/raw/*.csv.gz et
data/csv/*.csv puis alimente les 5 tables du keyspace `smartgrid`.

Technique : requêtes préparées + batchs UNLOGGED mono-partition (les 48
mesures d'un même compteur et d'un même jour vont sur le même nœud, ce
qui est le seul usage performant des batchs en Cassandra) + exécution
concurrente asynchrone.

Usage : python cassandra/charger_cassandra.py [--mois 1-12]
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import pandas as pd
from cassandra import ConsistencyLevel
from cassandra.cluster import Cluster, ExecutionProfile, EXEC_PROFILE_DEFAULT
from cassandra.concurrent import execute_concurrent, execute_concurrent_with_args
from cassandra.query import BatchStatement, BatchType

RACINE = Path(__file__).resolve().parent.parent
RAW, CSV = RACINE / "data" / "raw", RACINE / "data" / "csv"
HEURE_PLEINE = range(6, 22)      # HP : 06:00 - 21:59 ; HC : 22:00 - 05:59


def connexion():
    profil = ExecutionProfile(request_timeout=60, consistency_level=ConsistencyLevel.ONE)
    cluster = Cluster(["127.0.0.1"], port=9042,
                      execution_profiles={EXEC_PROFILE_DEFAULT: profil},
                      protocol_version=5)
    return cluster, cluster.connect("smartgrid")


def charger_referentiels(session):
    cli = pd.read_csv(CSV / "clients.csv")
    cpt = pd.read_csv(CSV / "compteurs.csv")
    zones = pd.read_csv(CSV / "zones.csv")
    df = cpt.merge(cli, on="id_client").merge(zones, on="code_zone")
    st = session.prepare(
        "INSERT INTO compteurs_par_zone (code_zone, type_client, id_compteur, id_client,"
        " nom_client, quartier, commune, code_region, modele, statut, puissance_kva)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)")
    args = [(r.code_zone, r.code_type, r.id_compteur, r.id_client, r.nom_client,
             r.quartier, r.commune, r.code_region, r.modele, r.statut, int(r.puissance_kva))
            for r in df.itertuples()]
    execute_concurrent_with_args(session, st, args, concurrency=50)
    print(f"  compteurs_par_zone        : {len(args):>9,} lignes")
    return df


def charger_evenements(session):
    ev = pd.read_csv(RAW / "evenements.csv", parse_dates=["debut", "fin"], keep_default_na=False)
    zones = pd.read_csv(CSV / "zones.csv").set_index("code_zone")["quartier"]
    coup = ev[ev.type_evenement == "COUPURE"]
    st = session.prepare(
        "INSERT INTO coupures_par_region_jour (code_region, jour, heure_debut, id_evenement,"
        " code_zone, quartier, heure_fin, duree_minutes, nb_clients_impactes, cause)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)")
    args = [(r.code_region, r.debut.date(), r.debut.to_pydatetime(), r.id_evenement,
             r.code_zone, zones[r.code_zone], r.fin.to_pydatetime(), int(r.duree_minutes),
             int(r.nb_clients_impactes), r.cause) for r in coup.itertuples()]
    execute_concurrent_with_args(session, st, args, concurrency=50)
    print(f"  coupures_par_region_jour  : {len(args):>9,} lignes")

    al = ev[ev.type_evenement == "ALERTE_SURCONSO"]
    st2 = session.prepare(
        "INSERT INTO evenements_par_compteur (id_compteur, mois, horodatage, id_evenement,"
        " type_evenement, detail) VALUES (?,?,?,?,?,?)")
    args2 = [(r.id_compteur, r.debut.strftime("%Y-%m"), r.debut.to_pydatetime(),
              r.id_evenement, r.type_evenement, r.cause) for r in al.itertuples()]
    execute_concurrent_with_args(session, st2, args2, concurrency=50)
    print(f"  evenements_par_compteur   : {len(args2):>9,} lignes")


def charger_mesures(session, mois: int, cpt_client: dict):
    t0 = time.time()
    df = pd.read_csv(RAW / f"mesures_2025-{mois:02d}.csv.gz", parse_dates=["horodatage"])
    df = df.sort_values(["id_compteur", "horodatage"])
    df["jour"] = df["horodatage"].dt.date
    st = session.prepare(
        "INSERT INTO mesures_par_compteur_jour (id_compteur, jour, horodatage, kwh, tension)"
        " VALUES (?,?,?,?,?)")

    def batchs():
        courant, b = None, None
        for idc, jour, h, k, v in zip(df.id_compteur.values, df.jour.values,
                                      df.horodatage.dt.to_pydatetime(), df.kwh.values,
                                      df.tension.values):
            cle = (idc, jour)
            if cle != courant:
                if b is not None:
                    yield b, None
                b = BatchStatement(batch_type=BatchType.UNLOGGED)
                courant = cle
            b.add(st, (idc, jour, h, float(k), float(v)))
        if b is not None:
            yield b, None

    # Exécution concurrente avec reprise : les batchs en échec (WriteTimeout quand le
    # nœud est saturé par une compaction) sont rejoués après une pause croissante.
    a_faire = [b for b, _ in batchs()]
    nb_part = len(a_faire)
    for tentative in range(1, 6):
        res = execute_concurrent(session, [(b, None) for b in a_faire], concurrency=32,
                                 raise_on_first_error=False)
        a_faire = [b for b, (ok, _) in zip(a_faire, res) if not ok]
        if not a_faire:
            break
        print(f"    tentative {tentative} : {len(a_faire)} batchs en échec, reprise dans {5 * tentative}s")
        time.sleep(5 * tentative)
    if a_faire:
        raise RuntimeError(f"{len(a_faire)} batchs non écrits après 5 tentatives")

    # Q4 : agrégats journaliers par client (le flux d'ingestion les maintient)
    df["hp"] = df["horodatage"].dt.hour.isin(HEURE_PLEINE)
    df["kwh_pos"] = df["kwh"].clip(lower=0)
    df["kwh_hp"] = df["kwh_pos"].where(df["hp"], 0.0)
    ag = df.groupby(["id_compteur", "jour"]).agg(
        kwh_total=("kwh_pos", "sum"), kwh_hp=("kwh_hp", "sum"),
        nb=("kwh", "size")).reset_index()
    ag["kwh_hc"] = ag["kwh_total"] - ag["kwh_hp"]
    st4 = session.prepare(
        "INSERT INTO conso_journaliere_client (id_client, mois, jour, id_compteur, kwh_total,"
        " kwh_hp, kwh_hc, nb_mesures) VALUES (?,?,?,?,?,?,?,?)")
    args4 = [(cpt_client[r.id_compteur], f"2025-{mois:02d}", r.jour, r.id_compteur,
              round(r.kwh_total, 4), round(r.kwh_hp, 4), round(r.kwh_hc, 4), int(r.nb))
             for r in ag.itertuples()]
    execute_concurrent_with_args(session, st4, args4, concurrency=50)
    dt = time.time() - t0
    print(f"  mois {mois:02d} : {len(df):>9,} mesures ({nb_part:,} partitions Q1) "
          f"+ {len(args4):,} agrégats Q4  en {dt:5.1f}s  ({len(df) / dt:,.0f} lignes/s)")
    return len(df)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mois", default="1-12", help="ex. 1-12 ou 3")
    a = ap.parse_args()
    deb, _, fin = a.mois.partition("-")
    mois = range(int(deb), int(fin or deb) + 1)
    cluster, session = connexion()
    try:
        print("Référentiels et événements :")
        ref = charger_referentiels(session)
        charger_evenements(session)
        cpt_client = dict(zip(ref.id_compteur, ref.id_client))
        print("Mesures (Q1) et agrégats journaliers (Q4) :")
        total = sum(charger_mesures(session, m, cpt_client) for m in mois)
        print(f"Total mesures chargées : {total:,}")
    finally:
        cluster.shutdown()


if __name__ == "__main__":
    main()
