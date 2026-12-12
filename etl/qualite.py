"""
Étape 4 - CONTRÔLE QUALITÉ
  Comparaison des volumes source / staging / cible, sommes de contrôle des kWh,
  taux de valeurs manquantes et aberrantes, intégrité référentielle, couverture
  météo. Résultats stockés dans dw.etl_qualite + rapport Markdown automatique.
"""
from __future__ import annotations

import logging
from datetime import datetime

import config

log = logging.getLogger("etl.qualite")


def _feu(valeur: float, seuils: tuple[float, float]) -> str:
    vert, orange = seuils
    return "OK" if valeur <= vert else ("ALERTE" if valeur <= orange else "KO")


def controler(conn, run_id: int, s: dict, i0: int, i1: int) -> list[tuple]:
    res = []

    def ajout(nom, valeur, seuil, resultat, commentaire=""):
        res.append((run_id, nom, valeur, seuil, resultat, commentaire))

    # 1. Volumes source -> staging (copie brute : doit être identique)
    ajout("01_volume_source_vs_staging", s["nb_staging"] - s["nb_source"], "= 0",
          "OK" if s["nb_staging"] == s["nb_source"] else "KO",
          f"Cassandra {s['nb_source']:,} / staging {s['nb_staging']:,}")
    # 2. Complétude cible / attendu
    compl = s["nb_cible"] / s["slots_attendus"] if s["slots_attendus"] else 0
    ajout("02_completude_cible", round(compl, 6), ">= 0,999", "OK" if compl >= 0.999 else
          ("ALERTE" if compl >= 0.99 else "KO"),
          f"{s['nb_cible']:,} lignes chargées / {s['slots_attendus']:,} demi-heures attendues")
    # 3. Somme de contrôle kWh (mesures valides source = mesures 'M' cible)
    ecart = abs(s["kwh_cible_mesure"] - s["kwh_source_valide"]) / max(s["kwh_source_valide"], 1)
    ajout("03_checksum_kwh_mesures", round(ecart, 8), "<= 0,01 %",
          _feu(ecart, config.SEUILS["ecart_kwh"]),
          f"source valide {s['kwh_source_valide']:,.1f} kWh / cible (M) {s['kwh_cible_mesure']:,.1f} kWh")
    # 4. Manquants
    tm = s["nb_manquantes"] / s["slots_attendus"]
    ajout("04_taux_manquants", round(tm, 6), "<= 2 %", _feu(tm, config.SEUILS["taux_manquants"]),
          f"{s['nb_manquantes']:,} manquantes, {s['nb_interpolees']:,} interpolées, "
          f"{s['nb_non_recuperables']:,} non récupérables")
    # 5. Aberrantes
    ta = s["nb_aberrantes"] / max(s["nb_source"], 1)
    ajout("05_taux_aberrantes", round(ta, 6), "<= 0,1 %", _feu(ta, config.SEUILS["taux_aberrantes"]),
          f"{s['nb_negatives']:,} négatives, {s['nb_pics']:,} pics (> {config.FACTEUR_PIC_P95} x P95)")
    # 6. Impact des corrections sur le total
    impact = (s["kwh_source_brut"] - s["kwh_cible"]) / max(s["kwh_source_brut"], 1)
    ajout("06_impact_corrections_kwh", round(impact, 6), "info", "OK",
          f"brut {s['kwh_source_brut']:,.1f} kWh -> cible {s['kwh_cible']:,.1f} kWh")

    with conn.cursor() as cur:
        # 7. Intégrité référentielle (FK suspendues pendant le COPY -> vérifiées ici)
        cur.execute("""
            SELECT
              (SELECT count(*) FROM dw.fait_consommation f WHERE f.id_date BETWEEN %(a)s AND %(b)s
                 AND NOT EXISTS (SELECT 1 FROM dw.dim_compteur d WHERE d.sk_compteur = f.sk_compteur))
            + (SELECT count(*) FROM dw.fait_consommation f WHERE f.id_date BETWEEN %(a)s AND %(b)s
                 AND NOT EXISTS (SELECT 1 FROM dw.dim_client d WHERE d.id_client_sk = f.id_client_sk))
            + (SELECT count(*) FROM dw.fait_consommation f WHERE f.id_date BETWEEN %(a)s AND %(b)s
                 AND NOT EXISTS (SELECT 1 FROM dw.dim_tarif d WHERE d.sk_tarif = f.sk_tarif))
            + (SELECT count(*) FROM dw.fait_consommation f WHERE f.id_date BETWEEN %(a)s AND %(b)s
                 AND f.id_meteo IS NOT NULL
                 AND NOT EXISTS (SELECT 1 FROM dw.dim_meteo d WHERE d.id_meteo = f.id_meteo))
        """, {"a": i0, "b": i1})
        orphelins = cur.fetchone()[0]
        ajout("07_integrite_referentielle", orphelins, "= 0", "OK" if orphelins == 0 else "KO",
              "clés étrangères orphelines dans fait_consommation")
        # 8. Cohérence SCD2 : la version de compteur utilisée est valide à la date du fait
        cur.execute("""
            SELECT count(*) FROM dw.fait_consommation f
            JOIN dw.dim_compteur c USING (sk_compteur) JOIN dw.dim_date d USING (id_date)
            WHERE f.id_date BETWEEN %s AND %s
              AND NOT d.date_complete BETWEEN c.date_debut AND c.date_fin
        """, (i0, i1))
        incoh = cur.fetchone()[0]
        ajout("08_coherence_scd2", incoh, "= 0", "OK" if incoh == 0 else "KO",
              "faits rattachés à une version de compteur non valide à leur date")
        # 9. Couverture météo
        cur.execute("""SELECT avg((id_meteo IS NOT NULL)::int)::numeric(7,6)
                       FROM dw.fait_consommation WHERE id_date BETWEEN %s AND %s""", (i0, i1))
        cov = float(cur.fetchone()[0] or 0)
        ajout("09_couverture_meteo", cov, "= 1", "OK" if cov >= 0.999 else "ALERTE",
              "part des mesures rattachées à une observation météo")
    # 10. Incidents
    ajout("10_incidents_source_vs_cible", s["nb_incidents_cible"] - s["nb_incidents_source"], "= 0",
          "OK" if s["nb_incidents_cible"] == s["nb_incidents_source"] else "KO",
          f"{s['nb_incidents_source']} coupures lues / {s['nb_incidents_cible']} chargées")

    with conn.cursor() as cur:
        cur.execute("DELETE FROM dw.etl_qualite WHERE id_run = %s", (run_id,))
        cur.executemany("INSERT INTO dw.etl_qualite VALUES (%s,%s,%s,%s,%s,%s)", res)
    conn.commit()
    return res


def rapport_markdown(run_id: int, periode: tuple, s: dict, controles: list[tuple],
                     detail_mois: list[dict], dims: dict, duree: float) -> str:
    config.DIR_QUALITE.mkdir(parents=True, exist_ok=True)
    icone = {"OK": "🟢 OK", "ALERTE": "🟠 ALERTE", "KO": "🔴 KO"}
    l = [f"# Rapport qualité ETL - exécution n°{run_id}", "",
         f"- **Généré le** : {datetime.now():%d/%m/%Y %H:%M:%S}",
         f"- **Fenêtre traitée** : {periode[0]} → {periode[1]} (chargement incrémental)",
         f"- **Durée** : {duree:,.1f} s", "",
         "## Synthèse des contrôles", "",
         "| Contrôle | Valeur | Seuil | Résultat | Détail |", "|---|---:|---|---|---|"]
    for _, nom, val, seuil, r, com in controles:
        l.append(f"| {nom} | {val} | {seuil} | {icone[r]} | {com} |")
    nb_ko = sum(c[4] == "KO" for c in controles)
    l += ["", f"**Bilan** : {len(controles) - nb_ko}/{len(controles)} contrôles sans anomalie bloquante.", "",
          "## Volumes par mois", "",
          "| Mois | Source Cassandra | Attendu | Chargé | Manquantes | Interpolées | Aberrantes | kWh chargés |",
          "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for m in detail_mois:
        l.append(f"| {m['mois']} | {m['nb_source']:,} | {m['slots_attendus']:,} | {m['nb_cible']:,} | "
                 f"{m['nb_manquantes']:,} | {m['nb_interpolees']:,} | {m['nb_aberrantes']:,} | "
                 f"{m['kwh_cible']:,.0f} |")
    l += ["", "## Dimensions", ""] + [f"- {k} : {v}" for k, v in dims.items()]
    l += ["", "## Règles appliquées", "",
          "- Mesure manquante : demi-heure absente de Cassandra pour un compteur connu.",
          f"- Aberrante : kWh négatif, ou pic > {config.FACTEUR_PIC_P95} × P95 mensuel du compteur et > {config.PIC_MIN_KWH} kWh.",
          f"- Interpolation linéaire sur la série du compteur, trous de {config.MAX_TROU_INTERPOLATION} demi-heures (6 h) maximum.",
          "- Les zéros pendant une coupure sont des mesures valides (tension nulle) et ne sont pas interpolés.",
          "- code_qualite : M = mesurée, I = interpolée, C = aberrante corrigée."]
    chemin = config.DIR_QUALITE / f"rapport_qualite_run_{run_id:03d}.md"
    chemin.write_text("\n".join(l), encoding="utf-8")
    return str(chemin)
