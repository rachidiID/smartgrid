"""
Étape 3 - CHARGEMENT : dimensions d'abord, faits ensuite.
  * SCD type 1 : régions, zones, types de client, clients (écrasement)
  * SCD type 2 : compteurs (statut) et tarifs (prix) -> date_debut / date_fin / est_courant
  * Faits : DELETE de la fenêtre (idempotence) puis COPY massif
"""
from __future__ import annotations

import logging
from datetime import date

import pandas as pd

from extraction import copy_df

log = logging.getLogger("etl.chargement")


def charger_dimensions_scd1(conn):
    sql = """
    INSERT INTO dw.dim_region (code_region, nom_region, chef_lieu, climat)
    SELECT code_region, nom_region, chef_lieu, climat FROM staging.stg_regions
    ON CONFLICT (code_region) DO UPDATE SET nom_region = EXCLUDED.nom_region,
        chef_lieu = EXCLUDED.chef_lieu, climat = EXCLUDED.climat;

    INSERT INTO dw.dim_zone (code_zone, quartier, commune, id_region, latitude, longitude)
    SELECT z.code_zone, z.quartier, z.commune, r.id_region, z.latitude, z.longitude
    FROM staging.stg_zones z JOIN dw.dim_region r USING (code_region)
    ON CONFLICT (code_zone) DO UPDATE SET quartier = EXCLUDED.quartier,
        commune = EXCLUDED.commune, id_region = EXCLUDED.id_region,
        latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude;

    INSERT INTO dw.dim_type_client (code_type, segment, niveau_tension, kva_min, kva_max)
    SELECT code_type, libelle, CASE WHEN code_type = 'IND' THEN 'MT' ELSE 'BT' END, kva_min, kva_max
    FROM staging.stg_types_client
    ON CONFLICT (code_type) DO UPDATE SET segment = EXCLUDED.segment,
        niveau_tension = EXCLUDED.niveau_tension, kva_min = EXCLUDED.kva_min, kva_max = EXCLUDED.kva_max;

    -- Clients : SCD1 ; on ne met à jour que si une valeur a réellement changé
    INSERT INTO dw.dim_client (id_client, nom_client, id_type_client, id_zone, adresse,
                               date_souscription, puissance_kva, code_tarif)
    SELECT c.id_client, c.nom_client, t.id_type_client, z.id_zone, c.adresse,
           c.date_souscription, c.puissance_kva, c.code_tarif
    FROM staging.stg_clients c
    JOIN dw.dim_type_client t ON t.code_type = c.code_type
    JOIN dw.dim_zone z ON z.code_zone = c.code_zone
    ON CONFLICT (id_client) DO UPDATE SET nom_client = EXCLUDED.nom_client,
        id_type_client = EXCLUDED.id_type_client, id_zone = EXCLUDED.id_zone,
        adresse = EXCLUDED.adresse, puissance_kva = EXCLUDED.puissance_kva,
        code_tarif = EXCLUDED.code_tarif, date_maj = now()
    WHERE (dw.dim_client.nom_client, dw.dim_client.id_zone, dw.dim_client.puissance_kva,
           dw.dim_client.code_tarif, dw.dim_client.adresse)
          IS DISTINCT FROM
          (EXCLUDED.nom_client, EXCLUDED.id_zone, EXCLUDED.puissance_kva,
           EXCLUDED.code_tarif, EXCLUDED.adresse);
    """
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def charger_compteurs_scd2(conn, fin_fenetre: date) -> dict:
    """SCD2 sur le statut des compteurs.
    1) nouveaux compteurs : version initiale (date_debut = date de pose)
    2) changements de statut datés <= fin de fenêtre et pas encore appliqués :
       on ferme la version courante (date_fin = veille, est_courant = false)
       et on ouvre une nouvelle version."""
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO dw.dim_compteur (id_compteur, id_client, modele, date_pose, statut, date_debut)
            SELECT s.id_compteur, s.id_client, s.modele, s.date_pose, s.statut, s.date_pose
            FROM staging.stg_compteurs s
            WHERE NOT EXISTS (SELECT 1 FROM dw.dim_compteur d WHERE d.id_compteur = s.id_compteur)
        """)
        nouveaux = cur.rowcount
        cur.execute("""
            SELECT ch.id_compteur, ch.date_effet, ch.nouveau_statut, ch.motif
            FROM staging.stg_compteurs_changements ch
            WHERE ch.date_effet <= %s
              AND NOT EXISTS (SELECT 1 FROM dw.dim_compteur d
                              WHERE d.id_compteur = ch.id_compteur AND d.date_debut = ch.date_effet)
            ORDER BY ch.date_effet, ch.id_compteur
        """, (fin_fenetre,))
        changements = cur.fetchall()
        for id_cpt, d_effet, statut, motif in changements:
            cur.execute("""
                WITH fermee AS (
                    UPDATE dw.dim_compteur SET date_fin = %(d)s::date - 1, est_courant = false
                    WHERE id_compteur = %(id)s AND est_courant AND date_debut < %(d)s
                    RETURNING id_compteur, id_client, modele, date_pose
                )
                INSERT INTO dw.dim_compteur (id_compteur, id_client, modele, date_pose, statut,
                                             motif_changement, date_debut)
                SELECT id_compteur, id_client, modele, date_pose, %(st)s, %(motif)s, %(d)s FROM fermee
            """, {"d": d_effet, "id": id_cpt, "st": statut, "motif": motif})
    conn.commit()
    log.info("Dim_Compteur : %d nouveaux, %d changements de statut (SCD2)", nouveaux, len(changements))
    return {"compteurs_nouveaux": nouveaux, "compteurs_versions": len(changements)}


def charger_tarifs_scd2(conn, fin_fenetre: date) -> dict:
    """SCD2 sur les prix : chaque nouvelle grille (date d'effet <= fin de fenêtre)
    ferme la version courante du même code tarif."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT s.code_tarif, s.libelle, t.id_type_client, s.prix_kwh_hp, s.prix_kwh_hc, s.date_effet
            FROM staging.stg_tarifs s JOIN dw.dim_type_client t ON t.code_type = s.code_type
            WHERE s.date_effet <= %s
              AND NOT EXISTS (SELECT 1 FROM dw.dim_tarif d
                              WHERE d.code_tarif = s.code_tarif AND d.date_debut = s.date_effet)
            ORDER BY s.date_effet, s.code_tarif
        """, (fin_fenetre,))
        nouvelles = cur.fetchall()
        for code, lib, id_type, hp, hc, d_effet in nouvelles:
            cur.execute("""UPDATE dw.dim_tarif SET date_fin = %s::date - 1, est_courant = false
                           WHERE code_tarif = %s AND est_courant AND date_debut < %s""",
                        (d_effet, code, d_effet))
            cur.execute("""INSERT INTO dw.dim_tarif (code_tarif, libelle, id_type_client,
                               prix_kwh_hp, prix_kwh_hc, date_debut)
                           VALUES (%s, %s, %s, %s, %s, %s)""", (code, lib, id_type, hp, hc, d_effet))
    conn.commit()
    log.info("Dim_Tarif : %d nouvelles versions (SCD2)", len(nouvelles))
    return {"tarifs_versions": len(nouvelles)}


def charger_meteo(conn, d0: date, d1: date) -> int:
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO dw.dim_meteo (id_region, id_date, heure, temperature, humidite,
                                      precipitations_mm, classe_temperature, categorie)
            SELECT r.id_region, to_char(m.date, 'YYYYMMDD')::int, m.heure, m.temperature,
                   m.humidite, m.precipitations_mm,
                   CASE WHEN m.temperature < 24 THEN '< 24 °C'
                        WHEN m.temperature < 27 THEN '24-27 °C'
                        WHEN m.temperature < 30 THEN '27-30 °C'
                        WHEN m.temperature < 33 THEN '30-33 °C'
                        ELSE '>= 33 °C' END,
                   CASE WHEN m.precipitations_mm >= 0.5 THEN 'Pluvieux'
                        WHEN m.temperature >= 33 THEN 'Très chaud'
                        WHEN m.temperature >= 30 THEN 'Chaud'
                        WHEN m.humidite < 45 THEN 'Sec (harmattan)'
                        ELSE 'Doux' END
            FROM staging.stg_meteo m JOIN dw.dim_region r USING (code_region)
            WHERE m.date BETWEEN %s AND %s
            ON CONFLICT (id_region, id_date, heure) DO NOTHING
        """, (d0, d1))
        n = cur.rowcount
    conn.commit()
    return n


def charger_facturation_historique(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO dw.fait_facturation_mensuelle (id_date, id_client_sk, kwh_facture)
            SELECT replace(f.mois, '-', '')::int * 100 + 1, c.id_client_sk, f.kwh_facture
            FROM staging.stg_facturation_2024 f JOIN dw.dim_client c USING (id_client)
            ON CONFLICT DO NOTHING
        """)
        n = cur.rowcount
    conn.commit()
    return n


def charger_faits_consommation(conn, fait: pd.DataFrame, d0: date, d1: date) -> int:
    """Idempotent : la fenêtre est d'abord supprimée, puis rechargée par COPY.
    Les contrôles de clés étrangères ligne à ligne sont suspendus pendant le COPY
    (session_replication_role = replica, technique classique de chargement en masse) ;
    l'intégrité référentielle est vérifiée ensuite par le module qualité."""
    i0, i1 = int(d0.strftime("%Y%m%d")), int(d1.strftime("%Y%m%d"))
    with conn.cursor() as cur:
        cur.execute("DELETE FROM dw.fait_consommation WHERE id_date BETWEEN %s AND %s", (i0, i1))
        cur.execute("SET LOCAL session_replication_role = replica")
        copy_df(cur, fait, "dw.fait_consommation")
    conn.commit()
    return len(fait)


def charger_incidents(conn, inc: pd.DataFrame, d0: date, d1: date) -> int:
    i0, i1 = int(d0.strftime("%Y%m%d")), int(d1.strftime("%Y%m%d"))
    with conn.cursor() as cur:
        cur.execute("DELETE FROM dw.fait_incidents WHERE id_date BETWEEN %s AND %s", (i0, i1))
        if not inc.empty:
            copy_df(cur, inc, "dw.fait_incidents")
    conn.commit()
    return len(inc)
