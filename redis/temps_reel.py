#!/usr/bin/env python3
"""
SmartGrid Analytics - Partie A : état temps réel dans Redis.

Rejoue chronologiquement le flux d'une journée (mesures lues dans Cassandra
+ événements) jusqu'à une heure "instantané", comme le ferait le consommateur
du flux temps réel des compteurs. Structures alimentées :

  compteur:{id}:derniere      HASH   dernière mesure (horodatage, kwh, tension, zone, segment)
  alerte:surconso:{id}        STRING alerte JSON, valable 24 h À PARTIR DE L'ALERTE (SET ... EXAT)
  alertes:index               SET    index des compteurs en alerte (nettoyé si TTL expiré)
  classement:conso:{jour}     ZSET   cumul kWh du jour par compteur (ZINCRBY) -> top 10
  coupures:en_cours:{zone}    STRING compteur INCR (début de coupure) / DECR (retour tension)
  coupures:zones              SET    zones ayant connu une coupure

Usage : python redis/temps_reel.py --jour 2025-06-17 --instant 20:00
"""
from __future__ import annotations

import argparse
import json
import time as horloge
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd
import redis
from cassandra.cluster import Cluster
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.query import tuple_factory

RACINE = Path(__file__).resolve().parent.parent
TTL_ALERTE = 24 * 3600


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jour", type=date.fromisoformat, default=date(2025, 6, 17))
    ap.add_argument("--instant", default="20:00")
    a = ap.parse_args()
    instant = datetime.combine(a.jour, time.fromisoformat(a.instant))

    r = redis.Redis(host="localhost", port=6380, decode_responses=True)
    r.flushdb()

    cli = pd.read_csv(RACINE / "data/csv/clients.csv")
    cpt = pd.read_csv(RACINE / "data/csv/compteurs.csv").merge(cli, on="id_client")
    info = cpt.set_index("id_compteur")[["code_zone", "code_type"]].to_dict("index")

    # Mesures du jour, lues dans Cassandra (requête Q1 par compteur)
    cluster = Cluster(["127.0.0.1"], port=9042, protocol_version=5)
    s = cluster.connect("smartgrid")
    s.row_factory = tuple_factory
    q1 = s.prepare("SELECT id_compteur, horodatage, kwh, tension FROM mesures_par_compteur_jour "
                   "WHERE id_compteur = ? AND jour = ?")
    lignes = []
    for ok, res in execute_concurrent_with_args(s, q1, [(c, a.jour) for c in info],
                                                concurrency=100, results_generator=True):
        lignes.extend(res)
    cluster.shutdown()
    mes = pd.DataFrame(lignes, columns=["id_compteur", "horodatage", "kwh", "tension"])
    mes = mes[mes.horodatage <= instant].sort_values("horodatage")

    ev = pd.read_csv(RACINE / "data/raw/evenements.csv", parse_dates=["debut", "fin"],
                     keep_default_na=False)
    ev = ev[(ev.debut.dt.date == a.jour) & (ev.debut <= instant)]

    # Fusion chronologique des deux flux
    flux = [(t, "M", row) for t, row in zip(mes.horodatage, mes.itertuples(index=False))]
    flux += [(row.debut, "E", row) for row in ev.itertuples(index=False)]
    flux.sort(key=lambda x: (x[0], x[1]))

    cle_top = f"classement:conso:{a.jour}"
    pipe = r.pipeline(transaction=False)
    nb_m = nb_e = 0
    for t, nature, row in flux:
        if nature == "M":
            z = info[row.id_compteur]
            pipe.hset(f"compteur:{row.id_compteur}:derniere", mapping={
                "horodatage": t.strftime("%Y-%m-%d %H:%M"), "kwh": round(row.kwh, 4),
                "tension": row.tension, "zone": z["code_zone"], "segment": z["code_type"]})
            if row.kwh > 0:
                pipe.zincrby(cle_top, round(row.kwh, 4), row.id_compteur)
            nb_m += 1
        else:
            if row.type_evenement == "COUPURE":
                pipe.incr(f"coupures:en_cours:{row.code_zone}")
                pipe.sadd("coupures:zones", row.code_zone)
            elif row.type_evenement == "RETOUR_TENSION":
                pipe.decr(f"coupures:en_cours:{row.code_zone}")
            elif row.type_evenement == "ALERTE_SURCONSO":
                # Échéance = heure de l'alerte + 24 h (EXAT), et non « maintenant + 24 h » :
                # dans un rejeu, l'alerte est plus ancienne que l'instant courant ; on
                # convertit donc l'horloge simulée en horloge réelle (instant du rejeu = maintenant).
                age_s = (instant - t).total_seconds()
                echeance = int(horloge.time() + TTL_ALERTE - age_s)
                pipe.set(f"alerte:surconso:{row.id_compteur}", json.dumps({
                    "horodatage": t.strftime("%Y-%m-%d %H:%M"), "zone": row.code_zone,
                    "detail": row.cause}, ensure_ascii=False), exat=echeance)
                pipe.sadd("alertes:index", row.id_compteur)
            nb_e += 1
        if len(pipe) > 5000:
            pipe.execute()
    pipe.expire(cle_top, 48 * 3600)       # le classement du jour expire après 48 h
    pipe.execute()
    print(f"Flux rejoué jusqu'au {instant:%d/%m/%Y %H:%M} : {nb_m:,} mesures, {nb_e} événements")
    print(f"Clés Redis : {r.dbsize():,} | mémoire utilisée : {r.info('memory')['used_memory_human']}")


if __name__ == "__main__":
    main()
