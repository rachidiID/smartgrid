#!/usr/bin/env python3
"""
SmartGrid Analytics - Orchestrateur ETL incrémental
===================================================
  Cassandra + CSV --(extraction)--> staging --(transformation)--> dw --(refresh)--> mart

Incrémental : la fenêtre commence au lendemain de la dernière période chargée
avec succès (table dw.etl_log) et se termine à --jusqua (défaut : fin de la source).
Le traitement est découpé par mois (maîtrise de la mémoire et du disque).
Idempotent : relancer une fenêtre la supprime puis la recharge.

Usage :
  python etl/etl_main.py                      # charge tout ce qui reste à charger
  python etl/etl_main.py --jusqua 2025-06-30  # charge jusqu'au 30 juin
  python etl/etl_main.py --reprendre-depuis 2025-03-01   # force une reprise
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, timedelta

import pandas as pd
import psycopg2

import config
import chargement as ch
import extraction as ex
import qualite as qa
import transformation as tr

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)-18s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("etl")


def decoupage_mensuel(d0: date, d1: date):
    while d0 <= d1:
        fin_mois = (d0.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        yield d0, min(fin_mois, d1)
        d0 = fin_mois + timedelta(days=1)


def rafraichir_marts(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT schemaname || '.' || matviewname FROM pg_matviews "
                    "WHERE schemaname = 'mart' ORDER BY 1")
        vues = [r[0] for r in cur.fetchall()]
        for v in vues:
            cur.execute(f"REFRESH MATERIALIZED VIEW {v}")
    conn.commit()
    return vues


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jusqua", type=date.fromisoformat, default=config.DATE_FIN_SOURCE)
    ap.add_argument("--reprendre-depuis", type=date.fromisoformat, default=None)
    a = ap.parse_args()

    conn = psycopg2.connect(**config.PG)
    conn.autocommit = False
    with conn.cursor() as cur:
        cur.execute("SELECT max(periode_fin) FROM dw.etl_log WHERE statut = 'SUCCES'")
        dernier = cur.fetchone()[0]
    debut = a.reprendre_depuis or (dernier + timedelta(days=1) if dernier else config.DATE_DEBUT_SOURCE)
    fin = min(a.jusqua, config.DATE_FIN_SOURCE)
    log.info("Dernier chargement réussi : %s -> fenêtre à traiter : %s -> %s", dernier, debut, fin)
    if debut > fin:
        log.info("Rien à charger : l'entrepôt est à jour.")
        return 0

    with conn.cursor() as cur:
        cur.execute("INSERT INTO dw.etl_log (periode_debut, periode_fin) VALUES (%s, %s) RETURNING id_run",
                    (debut, fin))
        run_id = cur.fetchone()[0]
    conn.commit()
    t0 = time.time()
    src = None
    try:
        # ---- Référentiels & dimensions --------------------------------------
        ex.extraire_referentiels(conn)
        ch.charger_dimensions_scd1(conn)
        dims = {}
        dims.update(ch.charger_compteurs_scd2(conn, fin))
        dims.update(ch.charger_tarifs_scd2(conn, fin))
        dims["meteo_lignes"] = ch.charger_meteo(conn, debut, fin)
        dims["facturation_2024_lignes"] = ch.charger_facturation_historique(conn)
        log.info("Dimensions chargées : %s", dims)

        # ---- Faits de consommation, mois par mois ---------------------------
        src = ex.SourceCassandra()
        cumul = {k: 0 for k in ("nb_source", "nb_staging", "slots_attendus", "nb_cible",
                                "nb_manquantes", "nb_interpolees", "nb_corrigees",
                                "nb_non_recuperables", "nb_aberrantes", "nb_negatives", "nb_pics",
                                "compteurs_sans_mesure")}
        cumul.update({k: 0.0 for k in ("kwh_source_brut", "kwh_source_valide", "kwh_cible",
                                       "kwh_cible_mesure")})
        detail = []
        for d0, d1 in decoupage_mensuel(debut, fin):
            tm = time.time()
            ref = tr.Referentiel.charger(conn, d0, d1)
            brut = src.mesures(ref.compteurs, d0, d1)                          # EXTRACT
            ex.vers_staging(conn, brut, "stg_mesures", run_id)
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM staging.stg_mesures WHERE run_id = %s", (run_id,))
                nb_stg = cur.fetchone()[0]
            fait, s = tr.transformer_mesures(brut, d0, d1, ref)                # TRANSFORM
            ch.charger_faits_consommation(conn, fait, d0, d1)                  # LOAD
            s["nb_staging"] = nb_stg
            for k in cumul:
                cumul[k] += s.get(k, 0)
            detail.append({"mois": d0.strftime("%Y-%m"), **s})
            with conn.cursor() as cur:
                cur.execute("TRUNCATE staging.stg_mesures")                    # libère le disque
            conn.commit()
            log.info("  %s : source %s | cible %s | interpolées %s | aberrantes %s | %.1fs",
                     d0.strftime("%Y-%m"), f"{s['nb_source']:,}", f"{s['nb_cible']:,}",
                     f"{s['nb_interpolees']:,}", f"{s['nb_aberrantes']:,}", time.time() - tm)

        # ---- Faits d'incidents ----------------------------------------------
        regions = pd.read_sql_query("SELECT code_region FROM dw.dim_region", conn).code_region.tolist()
        coup = src.coupures(regions, debut, fin)
        ex.vers_staging(conn, coup, "stg_coupures", run_id)
        zones = pd.read_sql_query("SELECT code_zone, id_zone, id_region FROM dw.dim_zone", conn)
        ref = tr.Referentiel.charger(conn, debut, fin)
        inc = tr.transformer_coupures(coup, dict(zip(zones.code_zone, zones.id_zone)),
                                      dict(zip(zones.code_zone, zones.id_region)), ref.meteo)
        cumul["nb_incidents_source"] = len(coup)
        cumul["nb_incidents_cible"] = ch.charger_incidents(conn, inc, debut, fin)

        # ---- Datamarts + statistiques ---------------------------------------
        vues = rafraichir_marts(conn)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("ANALYZE dw.fait_consommation; ANALYZE dw.fait_incidents;")
        conn.autocommit = False
        log.info("Vues matérialisées rafraîchies : %s", vues or "aucune (pas encore créées)")

        # ---- Contrôle qualité -----------------------------------------------
        i0, i1 = int(debut.strftime("%Y%m%d")), int(fin.strftime("%Y%m%d"))
        controles = qa.controler(conn, run_id, cumul, i0, i1)
        chemin = qa.rapport_markdown(run_id, (debut, fin), cumul, controles, detail, dims,
                                     time.time() - t0)
        nb_ko = sum(c[4] == "KO" for c in controles)
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE dw.etl_log SET fin_execution = now(), statut = %s,
                  nb_lignes_source = %s, nb_lignes_staging = %s, nb_lignes_cible = %s,
                  nb_interpolees = %s, nb_aberrantes = %s, kwh_source = %s, kwh_cible = %s,
                  taux_manquants = %s, nb_incidents = %s, message = %s
                WHERE id_run = %s""",
                ("SUCCES" if nb_ko == 0 else "ECHEC", cumul["nb_source"], cumul["nb_staging"],
                 cumul["nb_cible"], cumul["nb_interpolees"], cumul["nb_aberrantes"],
                 round(cumul["kwh_source_brut"], 4), round(cumul["kwh_cible"], 4),
                 round(cumul["nb_manquantes"] / max(cumul["slots_attendus"], 1), 4),
                 cumul["nb_incidents_cible"],
                 f"{nb_ko} contrôle(s) KO - rapport : {chemin}", run_id))
        conn.commit()
        log.info("Exécution %d terminée en %.1fs - %d contrôle(s) KO - %s",
                 run_id, time.time() - t0, nb_ko, chemin)
        return 0 if nb_ko == 0 else 2
    except Exception as e:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("UPDATE dw.etl_log SET fin_execution = now(), statut = 'ECHEC', message = %s "
                        "WHERE id_run = %s", (f"{type(e).__name__}: {e}"[:1000], run_id))
        conn.commit()
        log.exception("Échec de l'exécution %d", run_id)
        return 1
    finally:
        if src:
            src.fermer()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
