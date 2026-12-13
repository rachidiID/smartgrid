#!/usr/bin/env python3
"""
SmartGrid Analytics - Construction automatique de la restitution Metabase
=========================================================================
Crée, via l'API REST de Metabase :
  * le compte administrateur et la connexion à l'entrepôt PostgreSQL ;
  * les questions (requêtes SQL natives sur le schéma mart) ;
  * 3 tableaux de bord (stratégique, tactique, opérationnel) avec filtres
    cohérents, titres-messages calculés à partir des données et drill-through ;
  * des liens publics (lecture seule) pour les captures d'écran ;
  * un export JSON des tableaux de bord et des questions (metabase/export/).

Idempotence : relancer le script supprime puis recrée les tableaux de bord.
Usage : python metabase/setup_metabase.py
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import psycopg2

MB = "http://localhost:3000"
ADMIN = {"email": "admin@smartgrid.local", "password": "SmartGrid#2025",
         "first_name": "Cellule", "last_name": "Data"}
PG = dict(host="localhost", port=5434, dbname="smartgrid", user="smartgrid", password="smartgrid")
EXPORT = Path(__file__).resolve().parent / "export"
SESSION = {"id": None}

VERT, ORANGE, ROUGE, BLEU = "#2E9E5B", "#F2A33A", "#E05252", "#1F4E79"
# Une couleur fixe par segment, dans tous les tableaux de bord ; aucune ne reprend vert/orange/rouge (statuts)
COUL_SEG = {"Ménage": "#1F77B4", "Commerce": "#9467BD", "Administration": "#17BECF", "Industrie": "#7F7F7F"}
COUL_TRANCHE = {"Nuit": "#34495E", "Matin": "#F5CD79", "Après-midi": "#F19066",
                "Pointe soir": "#CF6A87", "Soirée": "#786FA6"}


# ---------------------------------------------------------------------------
def api(methode: str, chemin: str, corps=None, ok_404=False):
    data = json.dumps(corps).encode() if corps is not None else None
    req = urllib.request.Request(MB + chemin, data=data, method=methode)
    req.add_header("Content-Type", "application/json")
    if SESSION["id"]:
        req.add_header("X-Metabase-Session", SESSION["id"])
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = r.read().decode()
            return json.loads(txt) if txt else None
    except urllib.error.HTTPError as e:
        if ok_404 and e.code == 404:
            return None
        raise RuntimeError(f"{methode} {chemin} -> {e.code} {e.read().decode()[:500]}") from None


def attendre_metabase():
    for _ in range(120):
        try:
            if api("GET", "/api/health").get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(5)
    raise SystemExit("Metabase ne répond pas")


def connexion() -> int:
    props = api("GET", "/api/session/properties")
    if props.get("setup-token") and not props.get("has-user-setup"):
        r = api("POST", "/api/setup", {
            "token": props["setup-token"],
            "user": {**ADMIN, "site_name": "SmartGrid Analytics"},
            "prefs": {"site_name": "SmartGrid Analytics", "site_locale": "fr", "allow_tracking": False}})
        SESSION["id"] = r["id"]
    else:
        SESSION["id"] = api("POST", "/api/session", {"username": ADMIN["email"],
                                                     "password": ADMIN["password"]})["id"]
    print(f"Metabase {props.get('version', {}).get('tag')} - session ouverte")
    bases = api("GET", "/api/database")
    bases = bases.get("data", bases) if isinstance(bases, dict) else bases
    for b in bases:
        if b["name"] == "Entrepôt SmartGrid":
            return b["id"]
    b = api("POST", "/api/database", {
        "engine": "postgres", "name": "Entrepôt SmartGrid", "is_full_sync": True,
        "details": {"host": "postgres", "port": 5432, "dbname": "smartgrid", "user": "smartgrid",
                    "password": "smartgrid", "ssl": False, "schema-filters-type": "inclusion",
                    "schema-filters-patterns": "mart,dw"}})
    print(f"Base 'Entrepôt SmartGrid' connectée (id {b['id']})")
    return b["id"]


# ---------------------------------------------------------------------------
def valeurs():
    """Chiffres clés lus dans l'entrepôt pour formuler les titres-messages."""
    with psycopg2.connect(**PG) as c, c.cursor() as cur:
        def un(sql):
            cur.execute(sql)
            return cur.fetchone()
        v = {}
        v["conso"], v["n1"], v["var"], v["ca"], v["saidi"], v["saifi"], v["susp"] = un(
            "SELECT conso_mwh, conso_n1_mwh, variation_n1_pct, ca_millions_fcfa, saidi_min_client, "
            "saifi_coupures_client, taux_suspects_pct FROM mart.v_kpi_annuel")
        v["nb_rouge"] = un("SELECT count(*) FROM mart.v_kpi_tableau WHERE statut = 'Rouge'")[0]
        v["men_pointe"], v["men_fp"] = un("SELECT part_pointe_soir_pct, facteur_pointe FROM mart.v_pointe_segment WHERE segment = 'Ménage'")
        v["com_hc"] = un("SELECT part_hc_pct FROM mart.v_pointe_segment WHERE segment = 'Commerce'")[0]
        v["slope"], v["corr"] = un("SELECT round(regr_slope(kwh_par_client, temperature_moy)::numeric, 2), "
                                   "round(corr(temperature_moy, kwh_par_client)::numeric, 2) "
                                   "FROM mart.mv_meteo_conso_jour WHERE segment = 'Ménage'")
        cur.execute("SELECT quartier, saidi_min_client FROM mart.mv_qualite_service_zone ORDER BY 2 DESC LIMIT 5")
        v["top_saidi"] = cur.fetchall()
        v["reg_ca"] = un("SELECT nom_region, round(sum(montant) / (SELECT sum(montant) FROM mart.mv_conso_mensuelle_zone) * 100) "
                         "FROM mart.mv_conso_mensuelle_zone GROUP BY 1 ORDER BY 2 DESC LIMIT 1")
        v["nb_fraude"] = un("SELECT count(*) FROM mart.v_compteurs_suspects WHERE priorite = 1")[0]
        v["nb_panne"] = un("SELECT count(*) FROM mart.v_compteurs_suspects WHERE priorite = 2")[0]
        cur.execute("SELECT quartier, count(*) FROM mart.v_compteurs_suspects WHERE priorite = 1 "
                    "GROUP BY 1 HAVING count(*) = (SELECT max(n) FROM (SELECT count(*) n FROM "
                    "mart.v_compteurs_suspects WHERE priorite = 1 GROUP BY quartier) x) ORDER BY 1")
        r = cur.fetchall()
        v["zone_susp"] = (" et ".join(q for q, _ in r), r[0][1])
        v["cpt_demo"], v["jour_demo"] = un(
            "SELECT id_compteur, premiere_detection + 1 FROM mart.v_compteurs_suspects "
            "WHERE priorite = 1 ORDER BY baisse_pct DESC LIMIT 1")
        cur.execute("SELECT DISTINCT quartier FROM dw.dim_zone ORDER BY 1")
        v["zones"] = [r[0] for r in cur.fetchall()]
    return v


def fr(x, d=1):
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


# ---------------------------------------------------------------------------
TAGS = {
    "region": {"type": "text", "display-name": "Région"},
    "segment": {"type": "text", "display-name": "Segment"},
    "zone": {"type": "text", "display-name": "Zone"},
    "compteur": {"type": "text", "display-name": "Compteur", "default": None},
    "jour": {"type": "date", "display-name": "Jour", "default": None},
}


def carte(db: int, nom: str, sql: str, display: str, viz: dict | None = None,
          tags: list[str] | None = None, defauts: dict | None = None, desc: str = "") -> dict:
    tt = {}
    for t in tags or []:
        d = dict(TAGS[t])
        d.update(id=f"tag-{t}", name=t)
        if defauts and t in defauts:
            d["default"] = defauts[t]
            d["required"] = True
        tt[t] = d
    c = api("POST", "/api/card", {
        "name": nom, "description": desc or None, "display": display,
        "dataset_query": {"type": "native", "database": db,
                          "native": {"query": sql.strip(), "template-tags": tt}},
        "visualization_settings": viz or {}})
    return c


def tableau_de_bord(nom: str, desc: str, params: list[dict], cases: list[dict]) -> dict:
    for d in api("GET", "/api/dashboard") or []:
        if d["name"][:8] == nom[:8]:          # même numéro de vue : on remplace
            api("DELETE", f"/api/dashboard/{d['id']}")
    tb = api("POST", "/api/dashboard", {"name": nom, "description": desc})
    dashcards = []
    for i, c in enumerate(cases):
        dc = {"id": -(i + 1), "card_id": c.get("card", {}).get("id"), "row": c["row"], "col": c["col"],
              "size_x": c["w"], "size_y": c["h"], "parameter_mappings": [],
              "visualization_settings": c.get("viz", {})}
        for p in params:
            if c.get("card") and p["slug"] in c.get("tags", []):
                dc["parameter_mappings"].append({
                    "parameter_id": p["id"], "card_id": c["card"]["id"],
                    "target": ["variable", ["template-tag", p["slug"]]]})
        dashcards.append(dc)
    api("PUT", f"/api/dashboard/{tb['id']}", {"parameters": params, "dashcards": dashcards,
                                               "width": "full"})
    return tb


def texte(md: str, row: int, col: int, w: int, h: int) -> dict:
    return {"row": row, "col": col, "w": w, "h": h, "viz": {
        "virtual_card": {"name": None, "display": "text", "visualization_settings": {},
                         "dataset_query": {}, "archived": False},
        "text": md, "dashcard.background": False}}


def param(pid: str, nom: str, slug: str, valeurs_=None, type_="string/=", defaut=None) -> dict:
    p = {"id": pid, "name": nom, "slug": slug, "type": type_, "sectionId": "string"}
    if valeurs_:
        p["values_source_type"] = "static-list"
        p["values_source_config"] = {"values": valeurs_}
        p["values_query_type"] = "list"
    if type_.startswith("date"):
        p["sectionId"] = "date"
    if defaut is not None:
        p["default"] = defaut
    return p


# ---------------------------------------------------------------------------
def main():
    attendre_metabase()
    db = connexion()
    # Idempotence : suppression des questions créées lors d'une exécution précédente
    for c in api("GET", "/api/card") or []:
        if c.get("database_id") == db:
            api("DELETE", f"/api/card/{c['id']}", ok_404=True)
    for f in EXPORT.glob("dashboard_*.json"):
        f.unlink()
    v = valeurs()
    regions = ["Atlantique", "Borgou", "Littoral", "Ouémé"]
    segments = ["Administration", "Commerce", "Industrie", "Ménage"]
    p_region = param("p_region", "Région", "region", regions)
    p_segment = param("p_segment", "Segment", "segment", segments)
    R, S = "[[AND nom_region = {{region}}]]", "[[AND segment = {{segment}}]]"
    fmt_kpi = [{"columns": ["statut"], "type": "single", "operator": "=", "value": val,
                "color": col, "highlight_row": False}
               for val, col in (("Vert", VERT), ("Orange", ORANGE), ("Rouge", ROUGE))]

    # =================== 1. VUE STRATÉGIQUE ===================================
    k1 = carte(db, "Consommation 2025 (MWh)", "SELECT conso_mwh FROM mart.v_kpi_annuel", "scalar",
               {"scalar.suffix": " MWh", "scalar.decimals": 0})
    k2 = carte(db, "Variation N / N-1", "SELECT variation_n1_pct FROM mart.v_kpi_annuel", "scalar",
               {"scalar.suffix": " %", "scalar.prefix": "+", "scalar.decimals": 2})
    k3 = carte(db, "Chiffre d'affaires estimé", "SELECT ca_millions_fcfa FROM mart.v_kpi_annuel", "scalar",
               {"scalar.suffix": " M FCFA", "scalar.decimals": 1})
    kt = carte(db, "Tableau des KPI", """
        SELECT libelle AS "Indicateur", valeur AS "Valeur 2025", unite AS "Unité",
               objectif AS "Objectif", statut, atteinte_pct AS "Atteinte %", proprietaire AS "Responsable"
        FROM mart.v_kpi_tableau""", "table", {"table.column_formatting": fmt_kpi})
    evo = carte(db, "Évolution mensuelle N / N-1", f"""
        WITH n AS (SELECT mois, sum(kwh) / 1000 AS mwh FROM mart.mv_conso_mensuelle_zone
                   WHERE annee = 2025 {R} GROUP BY mois),
             n1 AS (SELECT d.mois, sum(f.kwh_facture) / 1000 AS mwh
                    FROM dw.fait_facturation_mensuelle f JOIN dw.dim_date d USING (id_date)
                    JOIN mart.v_client c USING (id_client_sk) WHERE d.annee = 2024 {R} GROUP BY d.mois)
        SELECT (ARRAY['01 janv.','02 févr.','03 mars','04 avr.','05 mai','06 juin','07 juil.',
                      '08 août','09 sept.','10 oct.','11 nov.','12 déc.'])[n.mois] AS "Mois",
               round(n.mwh, 1) AS "2025 (N)", round(n1.mwh, 1) AS "2024 (N-1)"
        FROM n JOIN n1 USING (mois) ORDER BY n.mois""", "line",
        {"graph.dimensions": ["Mois"], "graph.metrics": ["2025 (N)", "2024 (N-1)"],
         "graph.y_axis.title_text": "MWh", "graph.x_axis.title_text": "Mois",
         "graph.y_axis.auto_range": False, "graph.y_axis.min": 400, "graph.y_axis.max": 580,
         "graph.show_values": False,
         "series_settings": {"2025 (N)": {"color": BLEU}, "2024 (N-1)": {"color": "#A7B4C2", "line.style": "dashed"}}},
        tags=["region"])
    carto = carte(db, "Carte des zones", f"""
        SELECT z.quartier AS "Zone", z.commune AS "Commune", m.nom_region AS "Région",
               z.latitude, z.longitude, round(sum(m.kwh) / 1000, 1) AS "Conso MWh",
               round(sum(m.montant) / 1e6, 1) AS "CA M FCFA"
        FROM mart.mv_conso_mensuelle_zone m JOIN dw.dim_zone z USING (code_zone)
        WHERE TRUE {R}
        GROUP BY z.quartier, z.commune, m.nom_region, z.latitude, z.longitude""", "map",
        {"map.type": "pin", "map.latitude_column": "latitude", "map.longitude_column": "longitude",
         "map.pin_type": "markers", "map.center_latitude": 7.9, "map.center_longitude": 2.45,
         "map.zoom": 7}, tags=["region"])
    ca_reg = carte(db, "CA estimé par région et segment", f"""
        SELECT nom_region AS "Région", segment AS "Segment", round(sum(montant) / 1e6, 1) AS "CA (M FCFA)"
        FROM mart.mv_conso_mensuelle_zone WHERE TRUE {R} {S}
        GROUP BY 1, 2 ORDER BY 1, 2""", "bar",
        {"graph.dimensions": ["Région", "Segment"], "graph.metrics": ["CA (M FCFA)"],
         "stackable.stack_type": "stacked", "graph.y_axis.title_text": "M FCFA",
         "series_settings": {s: {"color": c} for s, c in COUL_SEG.items()}},
        tags=["region", "segment"])

    t1 = tableau_de_bord(
        f"1. Vue stratégique : la demande progresse de {fr(v['var'], 1)} %, la qualité de service est au rouge",
        "Pilotage annuel : KPI et objectifs, tendance N/N-1, répartition géographique du chiffre d'affaires.",
        [p_region, p_segment], [
            texte(f"## SmartGrid 2025 : la demande progresse (+{fr(v['var'], 1)} %), mais "
                  f"**{v['nb_rouge']} indicateurs sur 8 sont au rouge** (qualité de service et pertes)",
                  0, 0, 24, 2),
            {"card": k1, "row": 2, "col": 0, "w": 4, "h": 3, "viz": {"card.title":
             f"{fr(v['conso'], 0)} MWh consommés (objectif 6 000)"}},
            {"card": k2, "row": 2, "col": 4, "w": 4, "h": 3, "viz": {"card.title":
             f"+{fr(v['var'], 1)} % vs 2024 : sous l'objectif de +4 %"}},
            {"card": k3, "row": 2, "col": 8, "w": 4, "h": 3, "viz": {"card.title":
             f"{fr(v['ca'], 0)} M FCFA de CA estimé (objectif 680)"}},
            {"card": kt, "row": 2, "col": 12, "w": 12, "h": 7, "viz": {"card.title":
             f"SAIDI {fr(v['saidi'], 0)} min/client et {fr(v['susp'], 1)} % de compteurs suspects : priorités rouges"}},
            {"card": evo, "row": 5, "col": 0, "w": 12, "h": 6, "tags": ["region"], "viz": {"card.title":
             "Chaque mois de 2025 dépasse 2024 : croissance régulière de la demande"}},
            {"card": carto, "row": 9, "col": 12, "w": 12, "h": 8, "tags": ["region"], "viz": {"card.title":
             "Carte des 25 zones desservies (consommation et CA par zone)"}},
            {"card": ca_reg, "row": 11, "col": 0, "w": 12, "h": 6, "tags": ["region", "segment"], "viz": {"card.title":
             f"Le {v['reg_ca'][0]} génère {int(v['reg_ca'][1])} % du chiffre d'affaires"}},
        ])

    # =================== 2. VUE TACTIQUE ======================================
    profil = carte(db, "Profil de charge par segment", f"""
        WITH p AS (SELECT segment, id_temps, libelle, sum(kwh_total) / sum(nb_mesures) AS k
                   FROM mart.mv_profil_horaire WHERE TRUE {S} GROUP BY segment, id_temps, libelle)
        SELECT left(libelle, 5) AS "Heure", segment AS "Segment",
               round(k / avg(k) OVER (PARTITION BY segment), 2) AS "Indice de charge"
        FROM p ORDER BY id_temps, segment""", "line",
        {"graph.dimensions": ["Heure", "Segment"], "graph.metrics": ["Indice de charge"],
         "graph.y_axis.title_text": "Indice (1 = moyenne du segment)",
         "series_settings": {s: {"color": c} for s, c in COUL_SEG.items()}}, tags=["segment"])
    tranches = carte(db, "Répartition par tranche horaire", f"""
        SELECT segment AS "Segment", tranche AS "Tranche", round(sum(kwh_total) / 1000, 1) AS "MWh"
        FROM mart.mv_profil_horaire WHERE TRUE {S}
        GROUP BY segment, tranche, ordre_tranche ORDER BY segment, ordre_tranche""", "bar",
        {"graph.dimensions": ["Segment", "Tranche"], "graph.metrics": ["MWh"],
         "stackable.stack_type": "normalized", "graph.y_axis.title_text": "Part de la consommation",
         "series_settings": {t: {"color": c} for t, c in COUL_TRANCHE.items()}},
        tags=["segment"])
    meteo = carte(db, "Effet météo sur les ménages", f"""
        SELECT temperature_moy AS "Température moyenne du jour (°C)",
               round(kwh_par_client, 2) AS "kWh / ménage / jour", nom_region AS "Région"
        FROM mart.mv_meteo_conso_jour WHERE segment = 'Ménage' {R}""", "scatter",
        {"graph.dimensions": ["Température moyenne du jour (°C)", "Région"],
         "graph.metrics": ["kWh / ménage / jour"]}, tags=["region"])
    saidi = carte(db, "SAIDI par zone", f"""
        SELECT quartier AS "Zone", saidi_min_client AS "SAIDI (min/client)"
        FROM mart.mv_qualite_service_zone WHERE TRUE {R} ORDER BY 2 DESC LIMIT 10""", "row",
        {"graph.dimensions": ["Zone"], "graph.metrics": ["SAIDI (min/client)"],
         "series_settings": {"SAIDI (min/client)": {"color": ROUGE}}}, tags=["region"])
    classement = carte(db, "Classement des zones (qualité de service)", f"""
        SELECT RANK() OVER (ORDER BY saidi_min_client DESC) AS "Rang", quartier AS "Zone",
               nom_region AS "Région", nb_clients AS "Clients", nb_coupures AS "Coupures",
               duree_moyenne_min AS "Durée moy. (min)", saidi_min_client AS "SAIDI",
               saifi_coupures_client AS "SAIFI"
        FROM mart.mv_qualite_service_zone WHERE TRUE {R} ORDER BY 1""", "table",
        {"table.column_formatting": [{"columns": ["SAIDI"], "type": "range", "colors": ["#FFFFFF", ROUGE],
                                      "min_type": None, "max_type": None}]}, tags=["region"])
    cibles = carte(db, "Segments à cibler", f"""
        SELECT 'Part heures creuses (%)' AS "Indicateur", segment AS "Segment", part_hc_pct AS "Valeur"
        FROM mart.v_pointe_segment WHERE TRUE {S}
        UNION ALL
        SELECT 'Part pointe du soir (%)', segment, part_pointe_soir_pct
        FROM mart.v_pointe_segment WHERE TRUE {S}
        ORDER BY 1, 2""", "bar",
        {"graph.dimensions": ["Indicateur", "Segment"], "graph.metrics": ["Valeur"],
         "graph.y_axis.title_text": "% de la consommation du segment",
         "series_settings": {s_: {"color": c} for s_, c in COUL_SEG.items()}}, tags=["segment"])
    top = ", ".join(z for z, _ in v["top_saidi"][:3])
    t2 = tableau_de_bord(
        "2. Vue tactique : la pointe du soir est résidentielle, cinq zones concentrent les coupures",
        "Profil de charge, effet météo, qualité de service par zone et segments à cibler.",
        [p_region, p_segment], [
            texte(f"## Les ménages font la pointe du soir ({fr(v['men_pointe'], 1)} % de leur énergie entre 18 h et 22 h) "
                  f"et les coupures se concentrent à {v['top_saidi'][0][0]}, {v['top_saidi'][1][0]} et "
                  f"{v['top_saidi'][2][0]} : trois leviers, offre heures creuses, maintenance et pilotage de la pointe",
                  0, 0, 24, 2),
            {"card": profil, "row": 2, "col": 0, "w": 12, "h": 6, "tags": ["segment"], "viz": {"card.title":
             f"Les ménages consomment {fr(v['men_fp'], 1)}× leur moyenne de 18 h à 22 h : ils font la pointe du soir"}},
            {"card": tranches, "row": 2, "col": 12, "w": 12, "h": 6, "tags": ["segment"], "viz": {"card.title":
             f"La pointe du soir représente {fr(v['men_pointe'], 1)} % de la consommation des ménages"}},
            {"card": meteo, "row": 8, "col": 0, "w": 12, "h": 6, "tags": ["region"], "viz": {"card.title":
             f"+{fr(v['slope'], 2)} kWh par ménage et par °C : la chaleur pilote la demande résidentielle (r = {fr(v['corr'], 2)})"}},
            {"card": cibles, "row": 8, "col": 12, "w": 12, "h": 6, "tags": ["segment"], "viz": {"card.title":
             f"Les commerces ne consomment que {fr(v['com_hc'], 1)} % en heures creuses : cible n°1 d'une offre HC"}},
            {"card": saidi, "row": 14, "col": 0, "w": 10, "h": 7, "tags": ["region"], "viz": {"card.title":
             f"{top} : les zones au SAIDI le plus élevé"}},
            {"card": classement, "row": 14, "col": 10, "w": 14, "h": 7, "tags": ["region"], "viz": {"card.title":
             "Classement SAIDI / SAIFI des zones : priorités de maintenance préventive"}},
        ])

    # =================== 3. VUE OPÉRATIONNELLE ================================
    p_zone = param("p_zone", "Zone", "zone", v["zones"])
    p_cpt = param("p_compteur", "Compteur", "compteur", None, defaut=v["cpt_demo"])
    p_jour = param("p_jour", "Jour", "jour", None, type_="date/single", defaut=str(v["jour_demo"]))
    Z = "[[AND quartier = {{zone}}]]"
    n_susp = carte(db, "Compteurs suspects (fraude probable)", f"""
        SELECT count(*) FROM mart.v_compteurs_suspects WHERE priorite = 1 {R} {Z}""", "scalar",
        {}, tags=["region", "zone"])
    liste = carte(db, "Liste des compteurs suspects", f"""
        SELECT id_compteur, nom_client AS "Client", segment AS "Segment", quartier AS "Zone",
               to_char(premiere_detection, 'DD/MM/YYYY') AS "1re détection", baisse_pct AS "Baisse %",
               nb_semaines_alerte AS "Semaines en alerte", categorie AS "Catégorie"
        FROM mart.v_compteurs_suspects
        WHERE categorie <> 'Suspension (expliquée)' {R} {Z}
        ORDER BY priorite, baisse_pct DESC""", "table",
        {"table.column_formatting": [{"columns": ["Catégorie"], "type": "single", "operator": "contains",
                                      "value": "Fraude", "color": ROUGE, "highlight_row": False},
                                     {"columns": ["Catégorie"], "type": "single", "operator": "contains",
                                      "value": "Panne", "color": ORANGE, "highlight_row": False}]},
        tags=["region", "zone"])
    hebdo = carte(db, "Historique hebdomadaire du compteur", """
        SELECT d.debut_semaine AS "Semaine", round(sum(j.kwh), 1) AS "kWh / semaine"
        FROM mart.mv_conso_jour_client j JOIN dw.dim_date d USING (id_date)
        JOIN mart.v_client c USING (id_client_sk)
        WHERE c.id_compteur = {{compteur}}
        GROUP BY 1 ORDER BY 1""", "line",
        {"graph.dimensions": ["Semaine"], "graph.metrics": ["kWh / semaine"],
         "series_settings": {"kWh / semaine": {"color": ROUGE}}},
        tags=["compteur"], defauts={"compteur": v["cpt_demo"]})
    courbe = carte(db, "Courbe de charge du compteur (drill-through)", """
        SELECT left(a.libelle, 5) AS "Heure", a.kwh AS "Jour choisi", b.kwh AS "Même jour, 4 semaines avant"
        FROM mart.v_courbe_charge a
        LEFT JOIN mart.v_courbe_charge b ON b.id_compteur = a.id_compteur
              AND b.date_complete = a.date_complete - 28 AND b.libelle = a.libelle
        WHERE a.id_compteur = {{compteur}} AND a.date_complete = {{jour}}
        ORDER BY a.heure_debut""", "line",
        {"graph.dimensions": ["Heure"], "graph.metrics": ["Jour choisi", "Même jour, 4 semaines avant"],
         "graph.y_axis.title_text": "kWh / 30 min",
         "series_settings": {"Jour choisi": {"color": ROUGE},
                             "Même jour, 4 semaines avant": {"color": "#A7B4C2", "line.style": "dashed"}}},
        tags=["compteur", "jour"], defauts={"compteur": v["cpt_demo"], "jour": str(v["jour_demo"])})
    par_zone = carte(db, "Compteurs suspects par zone", f"""
        SELECT quartier AS "Zone", count(*) FILTER (WHERE priorite = 1) AS "Fraude probable",
               count(*) FILTER (WHERE priorite = 2) AS "Panne déclarée"
        FROM mart.v_compteurs_suspects WHERE priorite <= 2 {R} {Z}
        GROUP BY 1 ORDER BY 2 DESC, 3 DESC""", "row",
        {"graph.dimensions": ["Zone"], "graph.metrics": ["Fraude probable", "Panne déclarée"],
         "stackable.stack_type": "stacked",
         "series_settings": {"Fraude probable": {"color": ROUGE}, "Panne déclarée": {"color": ORANGE}}},
        tags=["region", "zone"])

    # Drill-through : clic sur un compteur de la liste -> filtre "Compteur" du tableau de bord
    clic = {"column_settings": {json.dumps(["name", "id_compteur"]): {
        "column_title": "Compteur (cliquer)",
        "click_behavior": {"type": "crossfilter", "parameterMapping": {"p_compteur": {
            "id": "p_compteur", "source": {"type": "column", "id": "id_compteur", "name": "id_compteur"},
            "target": {"type": "parameter", "id": "p_compteur"}}}}}}}
    t3 = tableau_de_bord(
        f"3. Vue opérationnelle : {v['nb_fraude']} compteurs à contrôler en priorité",
        "Ciblage des contrôles terrain : compteurs suspects, historique et courbe de charge (drill-through).",
        [p_region, p_zone, p_cpt, p_jour], [
            texte(f"## {v['nb_fraude']} compteurs à contrôler en priorité : chute de consommation > 70 % "
                  "sans explication (ni suspension, ni panne déclarée). *Cliquer sur un compteur pour voir son détail.*",
                  0, 0, 24, 2),
            {"card": n_susp, "row": 2, "col": 0, "w": 5, "h": 4, "tags": ["region", "zone"], "viz": {"card.title":
             f"{v['nb_fraude']} fraudes probables + {v['nb_panne']} pannes"}},
            {"card": liste, "row": 2, "col": 5, "w": 19, "h": 7, "tags": ["region", "zone"],
             "viz": {"card.title": "Compteurs suspects, du plus prioritaire au moins prioritaire", **clic}},
            {"card": par_zone, "row": 6, "col": 0, "w": 5, "h": 9, "tags": ["region", "zone"], "viz": {"card.title":
             f"{v['zone_susp'][0]} : {v['zone_susp'][1]} fraudes chacune"}},
            {"card": hebdo, "row": 9, "col": 5, "w": 9, "h": 6, "tags": ["compteur"], "viz": {"card.title":
             "Historique hebdomadaire : la rupture de consommation est nette"}},
            {"card": courbe, "row": 9, "col": 14, "w": 10, "h": 6, "tags": ["compteur", "jour"], "viz": {"card.title":
             "Courbe de charge à la demi-heure : jour choisi vs 4 semaines avant"}},
        ])

    # =================== Formats français ====================================
    api("PUT", "/api/setting/site-locale", {"value": "fr"})
    api("PUT", "/api/setting/custom-formatting", {"value": {
        "type/Number": {"number_separators": ", "},
        "type/Temporal": {"date_style": "DD/MM/YYYY", "date_separator": "/", "time_style": "HH:mm"}}})

    # =================== Partage public + export ==============================
    api("PUT", "/api/setting/enable-public-sharing", {"value": True})
    EXPORT.mkdir(exist_ok=True)
    liens = {}
    for tb in (t1, t2, t3):
        uuid = api("POST", f"/api/dashboard/{tb['id']}/public_link")["uuid"]
        liens[tb["name"]] = {"id": tb["id"], "interne": f"{MB}/dashboard/{tb['id']}",
                             "public": f"{MB}/public/dashboard/{uuid}"}
        complet = api("GET", f"/api/dashboard/{tb['id']}")
        (EXPORT / f"dashboard_{tb['id']}.json").write_text(json.dumps(complet, ensure_ascii=False, indent=2))
    cartes = [c for c in (api("GET", "/api/card") or []) if c.get("database_id") == db]
    (EXPORT / "questions.json").write_text(json.dumps(
        [{"id": c["id"], "name": c["name"], "display": c["display"],
          "sql": c["dataset_query"].get("native", {}).get("query")} for c in cartes],
        ensure_ascii=False, indent=2))
    (EXPORT / "liens.json").write_text(json.dumps(liens, ensure_ascii=False, indent=2))
    print(json.dumps(liens, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
