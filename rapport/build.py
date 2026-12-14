#!/usr/bin/env python3
"""
Génération des livrables du rapport à partir de rapport_smartgrid.html (source) :

  - numérote et légende les tableaux (attribut data-t), construit le sommaire paginé,
    la liste des figures et la liste des tableaux ;
  - injecte le dictionnaire de données lu dans PostgreSQL (ou dans dictionnaire.json si la base
    est arrêtée) ;
  - produit Rapport_SmartGrid_Analytics.pdf (Chrome, deux passes pour calculer les numéros de page),
    la version Word (.docx) et Note_de_synthese_DG.pdf.

Usage : python rapport/build.py            (depuis la racine du dépôt, venv activé)
Prérequis : google-chrome, pdftotext (poppler), soffice (LibreOffice), pip install -r rapport/requirements-rapport.txt
"""
from __future__ import annotations

import base64
import html
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dico_descriptions import TABLES, description  # noqa: E402

R = Path(__file__).resolve().parent
SRC = R / "rapport_smartgrid.html"
TMP = R / "_rapport_final.html"
PDF = R / "Rapport_SmartGrid_Analytics.pdf"
DOCX = R / "Rapport_SmartGrid_Analytics.docx"
NOTE_SRC = R / "note_de_synthese.html"
NOTE_PDF = R / "Note_de_synthese_DG.pdf"
CACHE_DICO = R / "dictionnaire.json"

CHROME = "google-chrome"


# ----------------------------------------------------------------------------- dictionnaire
def lire_dictionnaire() -> list[dict]:
    """Colonnes des tables du schéma dw (base PostgreSQL, sinon cache JSON)."""
    try:
        import psycopg2
        with psycopg2.connect(host="localhost", port=5434, dbname="smartgrid", user="smartgrid",
                              password="smartgrid", connect_timeout=3) as c, c.cursor() as cur:
            cur.execute("""
              select c.table_name, c.column_name,
                     case when c.data_type = 'character varying' then 'varchar(' || c.character_maximum_length || ')'
                          when c.data_type = 'character' then 'char(' || c.character_maximum_length || ')'
                          when c.data_type = 'numeric' then 'numeric(' || c.numeric_precision || ',' || c.numeric_scale || ')'
                          when c.data_type = 'timestamp without time zone' then 'timestamp'
                          when c.data_type = 'time without time zone' then 'time'
                          else c.data_type end,
                     c.is_nullable
              from information_schema.columns c
              where c.table_schema = 'dw' and c.table_name = any(%s)
              order by c.table_name, c.ordinal_position""", (list(TABLES),))
            cols = cur.fetchall()
            cur.execute("""
              select conrelid::regclass::text, contype, pg_get_constraintdef(oid)
              from pg_constraint where connamespace = 'dw'::regnamespace and contype in ('p', 'f')""")
            cles: dict[tuple[str, str], str] = {}
            for table, typ, d in cur.fetchall():
                table = table.replace("dw.", "")
                if typ == "p":
                    for col in re.findall(r"(\w+)", d.split("(", 1)[1].split(")")[0]):
                        cles[(table, col)] = "PK"
                else:
                    m = re.match(r"FOREIGN KEY \((\w+)\) REFERENCES dw\.(\w+)", d)
                    if m:
                        cles[(table, m.group(1))] = f"FK {m.group(2)}"
        data = [{"table": t, "colonne": col, "type": typ, "nul": nul == "YES", "cle": cles.get((t, col), "")}
                for t, col, typ, nul in cols]
        CACHE_DICO.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return data
    except Exception as e:  # base arrêtée : on utilise le cache
        print(f"  (base indisponible : {e.__class__.__name__}, utilisation de dictionnaire.json)")
        return json.loads(CACHE_DICO.read_text(encoding="utf-8"))


def dictionnaire_html() -> str:
    data = lire_dictionnaire()
    lignes = ['<table class="dico" data-t="Dictionnaire de données de l\'entrepôt (schéma dw)">',
              "<thead><tr><th>Colonne</th><th>Type</th><th>Null</th><th>Clé</th><th>Description</th></tr></thead><tbody>"]
    for table in TABLES:
        lignes.append(f'<tr class="tb"><td colspan="5"><b>{table}</b> : {TABLES[table]}</td></tr>')
        for d in (x for x in data if x["table"] == table):
            lignes.append(f'<tr><td><code>{d["colonne"]}</code></td><td>{d["type"]}</td><td>{"oui" if d["nul"] else "non"}</td>'
                          f'<td>{d["cle"]}</td><td>{html.escape(description(table, d["colonne"]))}</td></tr>')
    lignes.append("</tbody></table>")
    return "\n".join(lignes)


# ----------------------------------------------------------------------------- texte / pages
def norm_texte(t: str) -> str:
    t = unicodedata.normalize("NFKC", t)
    return re.sub(r"\s+", " ", t.replace("\u00a0", " ")).strip()


def norm(t: str) -> str:
    """Texte brut d'un fragment HTML (balises retirées, entités décodées)."""
    return norm_texte(html.unescape(re.sub(r"<[^>]+>", "", t)))


def pages_pdf(pdf: Path) -> list[str]:
    out = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    return [norm_texte(p) for p in out.split("\f")]


def construire_html(source: str, pages: dict[str, int] | None) -> tuple[str, list[tuple[str, str, str]]]:
    """Retourne (html final, entrées) ; entrées = (clé, type, texte) dans l'ordre du document."""
    s = source.replace("<!--DICTIONNAIRE-->", dictionnaire_html())
    # numérotation et légendes des tableaux
    n = 0

    def legende(m):
        nonlocal n
        n += 1
        cls = m.group(1)
        if not cls and any(k in m.group(2) for k in ("Cinq zones", "relations entre les tables")):
            cls = ' class="long"'
        return f'<table{cls}><caption>Tableau {n} - {m.group(2)}</caption>'
    s = re.sub(r'<table((?:\s+class="[^"]*")?) data-t="([^"]*)">', legende, s)

    # première ligne d'en-tête dans <thead> (répétée si le tableau change de page)
    s = re.sub(r"(</caption>)\s*(<tr>(?:(?!</tr>).)*?<th.*?</tr>)", r"\1<thead>\2</thead>", s, flags=re.S)
    s = re.sub(r"(</caption>)(?!<thead>)", r"\1", s)
    # entrées (ordre du document)
    entrees = []
    for m in re.finditer(r'<h1(?P<a>[^>]*)>(?P<t>.*?)</h1>|<h2[^>]*>(?P<t2>.*?)</h2>|'
                         r'<caption>(?P<c>.*?)</caption>|<figcaption>(?P<f>.*?)</figcaption>', s, re.S):
        if m.group("t") is not None:
            if "front" in m.group("a"):
                continue
            entrees.append(("h1", "h1", norm(m.group("t"))))
        elif m.group("t2") is not None:
            t = norm(m.group("t2"))
            if re.match(r"\d+\.\d+ ", t):
                entrees.append(("h2", "h2", t))
        elif m.group("c") is not None:
            entrees.append(("tab", "tab", norm(m.group("c"))))
        else:
            t = norm(m.group("f"))
            if t.startswith("Figure"):
                entrees.append(("fig", "fig", t))

    def p(texte):
        return str(pages.get(texte, 0)) if pages else "0"

    toc = ['<div class="toc">']
    for _, typ, t in entrees:
        if typ in ("h1", "h2"):
            toc.append(f'<div class="{"s" if typ == "h2" else ""}"><span class="t">{html.escape(t)}</span><span class="pts"></span>'
                       f'<span class="p">{p(t)}</span></div>')
    toc.append("</div>")
    lst = ['<div class="lst"><h2>Liste des figures</h2>']
    for _, typ, t in entrees:
        if typ == "fig":
            lst.append(f'<div><span class="t">{html.escape(t)}</span><span class="pts"></span><span class="p">{p(t)}</span></div>')
    lst.append("<h2>Liste des tableaux</h2>")
    for _, typ, t in entrees:
        if typ == "tab":
            lst.append(f'<div><span class="t">{html.escape(t)}</span><span class="pts"></span><span class="p">{p(t)}</span></div>')
    lst.append("</div>")
    s = s.replace("<!--TOC-->", "<!--TOC_DEBUT-->" + "\n".join(toc) + "<!--TOC_FIN-->")
    s = s.replace("<!--LISTES-->", "<!--LST_DEBUT-->" + "\n".join(lst) + "<!--LST_FIN-->")
    # style complémentaire pour le dictionnaire (long : la table peut se couper entre deux pages)
    s = s.replace("</style>", """  table.dico { page-break-inside: auto; font-size: 7.4pt; line-height: 1.12; }
  table.dico td, table.dico th { padding: 0.5px 4px; }
  table.dico code { font-size: 7.2pt; }
  table.dico tr { page-break-inside: avoid; } table.dico thead { display: table-header-group; }
  table.dico tr.tb td { font-size: 7.8pt; }
</style>""", 1)
    return s, entrees


def numeros_de_page(pdf: Path, entrees, decalage: int = 2) -> dict[str, int]:
    """Numéro de page final (la couverture est la page 1) de chaque entrée."""
    pages = pages_pdf(pdf)
    debut = next(i for i, t in enumerate(pages) if "Un distributeur d'électricité a déployé" in t)
    res, cur = {}, debut
    for _, _, t in entrees:
        cle = t[:48]
        for i in range(cur, len(pages)):
            if cle in pages[i]:
                res[t] = i + decalage
                cur = i
                break
        else:
            print("  ! introuvable dans le PDF :", t[:60])
    return res


def imprimer(html_path: Path, pdf: Path):
    subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", html_path.as_uri()], check=True, capture_output=True)


def fusionner_et_numeroter(couverture: Path, corps: Path, sortie: Path):
    """Couverture (page 1, sans numéro) + corps ; numéro centré en bas de chaque page suivante."""
    import io
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    cov, body = PdfReader(str(couverture)), PdfReader(str(corps))
    w = PdfWriter()
    for p in cov.pages[:1]:
        w.add_page(p)
    tampon = io.BytesIO()
    c = canvas.Canvas(tampon, pagesize=A4)
    for _ in body.pages:
        c.setFont("Times-Roman", 9.5)
        c.drawCentredString(A4[0] / 2, 9 * 72 / 25.4, str(c.getPageNumber() + 1))
        c.showPage()
    c.save()
    tampon.seek(0)
    nums = PdfReader(tampon)
    for p, n in zip(body.pages, nums.pages):
        page = w.add_page(p)
        page.merge_page(n)
    w.add_metadata({"/Title": "SmartGrid Analytics - Rapport de projet"})
    with open(sortie, "wb") as f:
        w.write(f)


# ----------------------------------------------------------------------------- rapport PDF
def separer(final: str) -> tuple[str, str]:
    """(document de couverture, document du corps) à partir du HTML complet."""
    m = re.search(r'<div class="garde">.*?</table>\s*</div>', final, re.S)
    couverture_html = m.group(0)
    corps = final.replace(couverture_html, "")
    style = re.search(r"<style>.*?</style>", final, re.S).group(0)
    cov = ('<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">'
           + style.replace("@page { size: A4; margin: 17mm; }", "@page { size: A4; margin: 0; }")
           + "</head><body>" + couverture_html + "</body></html>")
    return cov, corps


def rapport_pdf():
    source = SRC.read_text(encoding="utf-8")
    pages = None
    for passe in (1, 2, 3):
        final, entrees = construire_html(source, pages)
        TMP.write_text(final, encoding="utf-8")
        cov, corps = separer(final)
        f_cov, f_corps = R / "_couverture.html", R / "_corps.html"
        f_cov.write_text(cov, encoding="utf-8")
        f_corps.write_text(corps, encoding="utf-8")
        imprimer(f_cov, R / "_couverture.pdf")
        imprimer(f_corps, R / "_corps.pdf")
        fusionner_et_numeroter(R / "_couverture.pdf", R / "_corps.pdf", PDF)
        nouvelles = numeros_de_page(R / "_corps.pdf", entrees)
        print(f"  passe {passe} : {len(nouvelles)} numéros de page, {len(pages_pdf(PDF)) - 1} pages")
        if nouvelles == pages:
            break
        pages = nouvelles
    for f in ("_couverture.html", "_corps.html", "_couverture.pdf", "_corps.pdf"):
        (R / f).unlink(missing_ok=True)
    return entrees, pages


# ----------------------------------------------------------------------------- rapport DOCX
def rapport_docx(entrees, pages):
    from docx import Document
    from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm

    h = TMP.read_text(encoding="utf-8")
    # couverture : image de la page 1 du PDF (la mise en page à cellules fixes ne survit pas à l'import HTML)
    work = R / "_docx"
    work.mkdir(exist_ok=True)
    subprocess.run(["pdftoppm", "-r", "110", "-f", "1", "-l", "1", "-png", "-singlefile", str(PDF), str(work / "couv")], check=True)
    img = base64.b64encode((work / "couv.png").read_bytes()).decode()
    h = re.sub(r'<div class="garde">.*?</table>\s*</div>',
               f'<p style="text-align:center;page-break-after:always"><img src="data:image/png;base64,{img}" style="width:158mm"></p>',
               h, count=1, flags=re.S)
    # sommaire : champ Word inséré après conversion ; listes sans numéros de page
    h = re.sub(r"<!--TOC_DEBUT-->.*?<!--TOC_FIN-->", "<p>[[SOMMAIRE]]</p>", h, flags=re.S)
    h = re.sub(r'<span class="pts"></span><span class="p">\d+</span>', "", h)
    h = re.sub(r'<span class="pts"></span><span class="p">\d+</span>', "", h)
    from PIL import Image

    def dimension(m):
        chemin, large = m.group(2), 105 if m.group(1) else 165
        w, hh = Image.open(R / chemin).size
        haut = large * hh / w
        if haut > 225:
            large, haut = large * 225 / haut, 225
        return f'<figure{m.group(1)}><img src="{chemin}" style="width:{large:.0f}mm;height:{haut:.0f}mm"'
    h = re.sub(r'<figure( class="archi")?><img src="([^"]+\.png)"', dimension, h)
    h = re.sub(r'src="([^"]+\.png)"', lambda m: 'src="data:image/png;base64,'
               + base64.b64encode((R / m.group(1)).read_bytes()).decode() + '"', h)
    (work / "Rapport_SmartGrid_Analytics.html").write_text(h, encoding="utf-8")
    subprocess.run(["soffice", "--headless", "--convert-to", "docx:MS Word 2007 XML",
                    "--outdir", str(work), str(work / "Rapport_SmartGrid_Analytics.html")],
                   check=True, capture_output=True)
    d = Document(str(work / "Rapport_SmartGrid_Analytics.docx"))

    # --- page A4, marges, numéros de page
    for sec in d.sections:
        sec.page_width, sec.page_height = Mm(210), Mm(297)
        sec.left_margin = sec.right_margin = Mm(17)
        sec.top_margin = sec.bottom_margin = Mm(17)
        par = sec.footer.paragraphs[0] if sec.footer.paragraphs else sec.footer.add_paragraph()
        par.alignment = 1
        for typ, txt in (("begin", None), (None, "PAGE"), ("end", None)):
            run = par.add_run()
            if typ:
                el = OxmlElement("w:fldChar")
                el.set(qn("w:fldCharType"), typ)
            else:
                el = OxmlElement("w:instrText")
                el.set(qn("xml:space"), "preserve")
                el.text = txt
            run._r.append(el)

    # --- tableaux : largeur de la page, colonnes proportionnelles
    for t in d.tables:
        pr = t._tbl.tblPr
        for tag in ("w:tblW", "w:tblLayout"):
            for e in pr.findall(qn(tag)):
                pr.remove(e)
        w = OxmlElement("w:tblW")
        w.set(qn("w:type"), "pct")
        w.set(qn("w:w"), "5000")
        pr.append(w)
        lay = OxmlElement("w:tblLayout")
        lay.set(qn("w:type"), "autofit")
        pr.append(lay)
        grid = t._tbl.find(qn("w:tblGrid"))
        if grid is not None:
            cols = grid.findall(qn("w:gridCol"))
            tot = sum(int(c.get(qn("w:w"))) for c in cols) or 1
            cible = int(176 / 25.4 * 1440)
            for c in cols:
                c.set(qn("w:w"), str(max(300, int(int(c.get(qn("w:w"))) * cible / tot))))
        for row in t.rows:
            for cell in row.cells:
                tcw = cell._tc.tcPr.find(qn("w:tcW")) if cell._tc.tcPr is not None else None
                if tcw is not None:
                    tcw.set(qn("w:type"), "auto")
                    tcw.set(qn("w:w"), "0")

    # --- sommaire : champ TOC Word avec résultat en cache (numéros issus du PDF)
    for par in d.paragraphs:
        if "[[SOMMAIRE]]" in par.text:
            ancre = par
            break
    else:
        ancre = None
    if ancre is not None:
        lignes = [(t, pages.get(t, 0), typ) for _, typ, t in entrees if typ in ("h1", "h2")]
        for r in list(ancre.runs):
            r._r.getparent().remove(r._r)

        def fld(par, typ=None, instr=None):
            run = par.add_run()
            if instr:
                el = OxmlElement("w:instrText")
                el.set(qn("xml:space"), "preserve")
                el.text = instr
            else:
                el = OxmlElement("w:fldChar")
                el.set(qn("w:fldCharType"), typ)
            run._r.append(el)

        cur = ancre
        for k, (t, n, typ) in enumerate(lignes):
            if k:
                nouveau = OxmlElement("w:p")
                cur._p.addnext(nouveau)
                from docx.text.paragraph import Paragraph
                cur = Paragraph(nouveau, ancre._parent)
            cur.paragraph_format.tab_stops.add_tab_stop(Mm(176), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
            if typ == "h2":
                cur.paragraph_format.left_indent = Mm(6)
            if k == 0:
                fld(cur, "begin")
                fld(cur, instr=' TOC \\o "1-2" \\h \\z \\u ')
                fld(cur, "separate")
            cur.add_run(f"{t}\t{n}")
            if k == len(lignes) - 1:
                fld(cur, "end")
    # mise à jour des champs à l'ouverture (Word propose de rafraîchir le sommaire)
    upd = OxmlElement("w:updateFields")
    upd.set(qn("w:val"), "true")
    d.settings.element.append(upd)
    d.core_properties.title = "SmartGrid Analytics - Rapport de projet"
    d.save(str(DOCX))
    for f in work.iterdir():
        f.unlink()
    work.rmdir()


# ----------------------------------------------------------------------------- note de synthèse
def note_pdf():
    imprimer(NOTE_SRC, NOTE_PDF)
    n = len(pages_pdf(NOTE_PDF)) - 1
    print(f"  note de synthèse : {n} page(s)")


if __name__ == "__main__":
    print("Rapport PDF")
    entrees, pages = rapport_pdf()
    print("Rapport DOCX")
    rapport_docx(entrees, pages)
    print("Note de synthèse")
    note_pdf()
    TMP.unlink(missing_ok=True)
    print("terminé")
