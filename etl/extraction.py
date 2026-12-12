"""
Étape 1 - EXTRACTION
  * mesures et coupures lues dans Cassandra (requêtes par partition, Q1 et Q3)
  * référentiels lus dans les fichiers CSV
  -> copie brute dans le schéma staging de PostgreSQL
"""
from __future__ import annotations

import io
import logging
from datetime import date, datetime, timedelta

import pandas as pd
from cassandra.cluster import Cluster, ExecutionProfile, EXEC_PROFILE_DEFAULT
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.query import tuple_factory

import config

log = logging.getLogger("etl.extraction")

REFERENTIELS = {
    # fichier CSV -> table staging
    "regions.csv": "stg_regions",
    "zones.csv": "stg_zones",
    "types_client.csv": "stg_types_client",
    "clients.csv": "stg_clients",
    "compteurs.csv": "stg_compteurs",
    "compteurs_changements.csv": "stg_compteurs_changements",
    "tarifs.csv": "stg_tarifs",
    "meteo.csv": "stg_meteo",
    "historique_facturation_2024.csv": "stg_facturation_2024",
}


def copy_df(cur, df: pd.DataFrame, table: str, colonnes: list[str] | None = None):
    """Chargement en masse PostgreSQL (COPY ... FROM STDIN), bien plus rapide qu'INSERT."""
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    cols = f"({', '.join(colonnes or df.columns)})"
    cur.copy_expert(f"COPY {table} {cols} FROM STDIN WITH (FORMAT csv, NULL '\\N')", buf)


def extraire_referentiels(conn) -> dict[str, int]:
    """CSV -> staging (TRUNCATE + COPY). Retourne le nombre de lignes par table."""
    volumes = {}
    with conn.cursor() as cur:
        for fichier, table in REFERENTIELS.items():
            df = pd.read_csv(config.DIR_CSV / fichier, keep_default_na=False, na_values=[""])
            cur.execute(f"TRUNCATE staging.{table}")
            copy_df(cur, df, f"staging.{table}")
            volumes[table] = len(df)
    conn.commit()
    log.info("Référentiels CSV -> staging : %s", volumes)
    return volumes


class SourceCassandra:
    def __init__(self):
        profil = ExecutionProfile(request_timeout=60, row_factory=tuple_factory)
        self.cluster = Cluster(config.CASSANDRA_HOSTS, port=config.CASSANDRA_PORT,
                               execution_profiles={EXEC_PROFILE_DEFAULT: profil},
                               protocol_version=5)
        self.session = self.cluster.connect(config.KEYSPACE)
        self.q1 = self.session.prepare(
            "SELECT id_compteur, horodatage, kwh, tension FROM mesures_par_compteur_jour "
            "WHERE id_compteur = ? AND jour = ?")
        self.q3 = self.session.prepare(
            "SELECT id_evenement, code_region, code_zone, quartier, heure_debut, heure_fin, "
            "duree_minutes, nb_clients_impactes, cause FROM coupures_par_region_jour "
            "WHERE code_region = ? AND jour = ?")

    def fermer(self):
        self.cluster.shutdown()

    def _lire(self, stmt, params) -> list[tuple]:
        lignes = []
        for ok, res in execute_concurrent_with_args(
                self.session, stmt, params, concurrency=config.CONCURRENCE_CASSANDRA,
                raise_on_first_error=True, results_generator=True):
            lignes.extend(res)
        return lignes

    def mesures(self, compteurs: list[str], d0: date, d1: date) -> pd.DataFrame:
        """Une requête Q1 par (compteur, jour) : chaque lecture touche une seule partition."""
        jours = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
        params = [(c, j) for c in compteurs for j in jours]
        lignes = self._lire(self.q1, params)
        df = pd.DataFrame(lignes, columns=["id_compteur", "horodatage", "kwh", "tension"])
        log.info("Cassandra Q1 : %d requêtes-partitions, %d mesures (%s -> %s)",
                 len(params), len(df), d0, d1)
        return df

    def coupures(self, regions: list[str], d0: date, d1: date) -> pd.DataFrame:
        jours = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
        params = [(r, j) for r in regions for j in jours]
        lignes = self._lire(self.q3, params)
        return pd.DataFrame(lignes, columns=[
            "id_evenement", "code_region", "code_zone", "quartier", "heure_debut",
            "heure_fin", "duree_minutes", "nb_clients_impactes", "cause"])


def vers_staging(conn, df: pd.DataFrame, table: str, run_id: int, vider: bool = True):
    with conn.cursor() as cur:
        if vider:
            cur.execute(f"TRUNCATE staging.{table}")
        d = df.copy()
        d["run_id"] = run_id
        copy_df(cur, d, f"staging.{table}")
    conn.commit()
