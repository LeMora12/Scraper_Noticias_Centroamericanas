# -*- coding: utf-8 -*-
"""
scraper_centroamerica.py
Busca noticias sobre muertes y accidentes laborales en
Centroamerica: Guatemala, El Salvador, Nicaragua, Costa Rica,
Panama, Belice. Dos periodicos por pais.

Genera un PDF en la carpeta Noticias_Centroamerica/.
"""

import os, re, time, unicodedata, difflib
import xml.etree.ElementTree as ET
from datetime import datetime
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Tuple
import requests
from bs4 import BeautifulSoup

# ═══════════════════════════════════════════════════════════════════
# 1. CONSTANTES
# ═══════════════════════════════════════════════════════════════════

CARPETA_SALIDA   = "Noticias_Centroamerica"
FECHA_INICIO     = "2022-01-01"
FECHA_FIN        = "2025-12-31"
PER_PAGE         = 100
MAX_PAGINAS      = 30
TIMEOUT          = 15
PAUSA            = 0.5
UMBRAL_SIMILITUD = 0.85

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es,en;q=0.9",
}

# Colores por pais para el PDF
COLORES_PAIS: Dict[str, str] = {
    "Guatemala":   "#1a6b2b",
    "El Salvador": "#1a3f8f",
    "Nicaragua":   "#8f1a1a",
    "Costa Rica":  "#0e6b5a",
    "Panama":      "#7a1a7a",
    "Belice":      "#1a4f6b",
}

# Registro de periodicos — verificados con API WordPress activa
# (API OK = cobertura historica desde 2022; RSS = solo contenido reciente)
PERIODICOS: List[Dict] = [
    # Guatemala — API OK: La Hora 78k arts, Plaza Publica 3.7k arts
    {"pais": "Guatemala",   "nombre": "La Hora GT",
     "wp":  "https://lahora.gt/wp-json/wp/v2/posts",
     "rss": "https://lahora.gt/feed/"},
    {"pais": "Guatemala",   "nombre": "Plaza Publica GT",
     "wp":  "https://plazapublica.com.gt/wp-json/wp/v2/posts",
     "rss": "https://plazapublica.com.gt/feed/"},
    # El Salvador — API OK: La Pagina 57k arts, Diario El Salvador 151k arts
    {"pais": "El Salvador", "nombre": "La Pagina SV",
     "wp":  "https://www.lapagina.com.sv/wp-json/wp/v2/posts",
     "rss": "https://www.lapagina.com.sv/feed/"},
    {"pais": "El Salvador", "nombre": "Diario El Salvador",
     "wp":  "https://diarioelsalvador.com/wp-json/wp/v2/posts",
     "rss": "https://diarioelsalvador.com/feed/"},
    # Nicaragua — API OK: Divergentes 3.7k arts, Confidencial Digital 15k arts
    # (La Prensa y Confidencial .com.ni fueron incautados por el gobierno)
    {"pais": "Nicaragua",   "nombre": "Divergentes",
     "wp":  "https://divergentes.com/wp-json/wp/v2/posts",
     "rss": "https://divergentes.com/feed/"},
    {"pais": "Nicaragua",   "nombre": "Confidencial Digital",
     "wp":  "https://confidencial.digital/wp-json/wp/v2/posts",
     "rss": "https://confidencial.digital/feed/"},
    # Costa Rica — API OK: Diario Extra 109k arts, Semanario UCR 23k arts
    {"pais": "Costa Rica",  "nombre": "Diario Extra CR",
     "wp":  "https://www.diarioextra.com/wp-json/wp/v2/posts",
     "rss": "https://www.diarioextra.com/feed/"},
    {"pais": "Costa Rica",  "nombre": "Semanario Universidad",
     "wp":  "https://semanariouniversidad.com/wp-json/wp/v2/posts",
     "rss": "https://semanariouniversidad.com/feed/"},
    # Panama — ningun medio usa WordPress con API publica accesible;
    # se usa RSS (cobertura reciente unicamente)
    {"pais": "Panama",      "nombre": "La Prensa Panama",
     "wp":  "https://www.prensa.com/wp-json/wp/v2/posts",
     "rss": "https://www.prensa.com/feed/"},
    {"pais": "Panama",      "nombre": "Panama America",
     "wp":  "https://www.panamaamerica.com.pa/wp-json/wp/v2/posts",
     "rss": "https://www.panamaamerica.com.pa/feed/"},
    # Belice — API OK: Breaking Belize 41k arts, Amandala 8.3k arts
    {"pais": "Belice",      "nombre": "Breaking Belize News",
     "wp":  "https://www.breakingbelizenews.com/wp-json/wp/v2/posts",
     "rss": "https://www.breakingbelizenews.com/feed/"},
    {"pais": "Belice",      "nombre": "Amandala",
     "wp":  "https://amandala.com.bz/news/wp-json/wp/v2/posts",
     "rss": "https://amandala.com.bz/news/feed/"},
]

# ═══════════════════════════════════════════════════════════════════
# 2. MODELO DE DATOS
# ═══════════════════════════════════════════════════════════════════

@dataclass
class Noticia:
    titulo:    str
    fecha:     Optional[str]
    enlace:    str
    contenido: str
    medios:    List[str] = field(default_factory=list)
    pais:      str = ""
    metodo:    str = ""   # "wp" o "rss"
    _fecha_dt: Optional[datetime] = None

# ═══════════════════════════════════════════════════════════════════
# 3. UTILIDADES
# ═══════════════════════════════════════════════════════════════════

def normalizar_texto(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")

def limpiar_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"&[a-zA-Z]+;", " ", s)
    s = re.sub(r"&#\d+;", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def parsear_iso(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s[:19], fmt)
            return dt.replace(tzinfo=None)
        except ValueError:
            continue
    return None

def parsear_fecha_rss(s: str) -> Optional[datetime]:
    if not s:
        return None
    s = re.sub(r"\s+", " ", s.strip())
    for fmt in ("%a, %d %b %Y %H:%M:%S %z",
                "%a, %d %b %Y %H:%M:%S GMT",
                "%a, %d %b %Y %H:%M:%S +0000"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=None)
        except ValueError:
            continue
    m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
    return parsear_iso(m.group(1)) if m else None

def en_rango(dt: Optional[datetime], ini: datetime, fin: datetime) -> bool:
    return dt is not None and ini <= dt <= fin

def _cumple_filtro_ocupacion(titulo: str, contenido: str,
                              ocup_norm: List[str]) -> bool:
    if not ocup_norm:
        return True
    texto = normalizar_texto(titulo) + " " + normalizar_texto(contenido)
    return any(oc in texto for oc in ocup_norm)

def _cumple_palabras_clave(titulo: str, contenido: str,
                            palabras_norm: List[str]) -> bool:
    if not palabras_norm:
        return True
    texto = normalizar_texto(titulo) + " " + normalizar_texto(contenido)
    return any(p in texto for p in palabras_norm)

def fmt_fecha(fecha_str: Optional[str]) -> str:
    if not fecha_str or len(fecha_str) < 10:
        return "Sin fecha"
    try:
        dt = datetime.fromisoformat(fecha_str[:10])
        meses = ["ene","feb","mar","abr","may","jun",
                 "jul","ago","sep","oct","nov","dic"]
        return f"{dt.day:02d} {meses[dt.month-1]} {dt.year}"
    except Exception:
        return fecha_str[:10]

# ═══════════════════════════════════════════════════════════════════
# 4. ACCESO A PERIÓDICOS
# ═══════════════════════════════════════════════════════════════════

def probar_wp_api(wp_url: str) -> bool:
    try:
        r = requests.get(wp_url, headers=HEADERS,
                         params={"per_page": 1}, timeout=8)
        return r.status_code == 200 and isinstance(r.json(), list)
    except Exception:
        return False


def obtener_via_wp(periodico: Dict,
                   terminos: List[str],
                   palabras_norm: List[str],
                   fecha_ini: str,
                   fecha_fin: str,
                   ocup_norm: List[str]) -> List[Noticia]:
    wp_url = periodico["wp"]
    nombre = periodico["nombre"]
    pais   = periodico["pais"]
    noticias: List[Noticia] = []
    urls_vistas: set = set()

    ini_dt = parsear_iso(f"{fecha_ini}T00:00:00") or datetime.min
    fin_dt = parsear_iso(f"{fecha_fin}T23:59:59") or datetime.max

    for termino in terminos:
        pagina = 1
        total_paginas = None
        while pagina <= MAX_PAGINAS:
            params = {
                "search":   termino,
                "after":    f"{fecha_ini}T00:00:00",
                "before":   f"{fecha_fin}T23:59:59",
                "per_page": PER_PAGE,
                "orderby":  "date",
                "order":    "desc",
                "_fields":  "title,date,link,excerpt,content",
                "page":     pagina,
            }
            try:
                r = requests.get(wp_url, headers=HEADERS,
                                 params=params, timeout=TIMEOUT)
            except requests.RequestException as e:
                print(f"      [ERROR red] {e}")
                break

            if r.status_code in (400, 404) and pagina > 1:
                break
            if r.status_code != 200:
                break

            if total_paginas is None:
                total_paginas = int(r.headers.get("X-WP-TotalPages", 1) or 1)
                total = r.headers.get("X-WP-Total", "?")
                print(f"      '{termino}': {total} arts ({total_paginas} pag)")

            try:
                lote = r.json()
            except ValueError:
                break
            if not isinstance(lote, list) or not lote:
                break

            for item in lote:
                titulo  = limpiar_html(item.get("title",   {}).get("rendered", ""))
                enlace  = (item.get("link") or "").strip()
                if not titulo or not enlace or enlace in urls_vistas:
                    continue
                cuerpo    = (item.get("content", {}).get("rendered", "")
                             or item.get("excerpt", {}).get("rendered", ""))
                contenido = limpiar_html(cuerpo)
                fecha_str = item.get("date", "")
                fecha_dt  = parsear_iso(fecha_str)

                if not en_rango(fecha_dt, ini_dt, fin_dt):
                    continue
                if not _cumple_palabras_clave(titulo, contenido, palabras_norm):
                    continue
                if not _cumple_filtro_ocupacion(titulo, contenido, ocup_norm):
                    continue

                urls_vistas.add(enlace)
                noticias.append(Noticia(
                    titulo=titulo, fecha=fecha_str, enlace=enlace,
                    contenido=contenido, medios=[nombre],
                    pais=pais, metodo="wp", _fecha_dt=fecha_dt,
                ))

            if pagina >= total_paginas:
                break
            pagina += 1
            time.sleep(PAUSA)

    return noticias


def obtener_via_rss(periodico: Dict,
                    palabras_norm: List[str],
                    ocup_norm: List[str],
                    ini_dt: datetime,
                    fin_dt: datetime) -> List[Noticia]:
    rss_url = periodico["rss"]
    nombre  = periodico["nombre"]
    pais    = periodico["pais"]
    noticias: List[Noticia] = []
    NS_CONTENT = "http://purl.org/rss/1.0/modules/content/"

    try:
        r = requests.get(rss_url, headers=HEADERS, timeout=TIMEOUT)
        r.encoding = "utf-8"
    except requests.RequestException as e:
        print(f"      [ERROR RSS] {e}")
        return []

    if r.status_code != 200:
        print(f"      [ERROR RSS] HTTP {r.status_code}")
        return []

    items_et = []
    items_bs = []
    uso_bs   = False

    # Intento 1: ET con limpieza previa del XML
    try:
        texto_xml = r.content.decode("utf-8", errors="replace")
        texto_xml = re.sub(r"<\?xml[^>]+\?>", "", texto_xml, count=1).strip()
        texto_xml = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", texto_xml)
        # Escapar & sueltos que rompen el parser XML
        texto_xml = re.sub(
            r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)",
            "&amp;", texto_xml)
        root = ET.fromstring(texto_xml.encode("utf-8"))
        canal = root.find("channel")
        items_et = canal.findall("item") if canal is not None else root.findall(".//item")
    except ET.ParseError:
        # Intento 2: BeautifulSoup como fallback (mas permisivo)
        uso_bs = True
        soup_rss = BeautifulSoup(r.content, "html.parser")
        items_bs = soup_rss.find_all("item")

    total = len(items_et) if not uso_bs else len(items_bs)
    print(f"      RSS{'(bs)' if uso_bs else ''}: {total} articulos recientes")
    if total == 0:
        return []

    def _texto_et(item, tag):
        return item.findtext(tag, "") or ""

    def _texto_bs(item, tag):
        t = item.find(tag)
        return t.get_text(strip=True) if t else ""

    for item in (items_bs if uso_bs else items_et):
        if uso_bs:
            titulo_raw     = _texto_bs(item, "title")
            enlace         = _texto_bs(item, "link") or _texto_bs(item, "guid")
            fecha_raw      = _texto_bs(item, "pubdate")
            desc           = _texto_bs(item, "description")
            contenido_full = _texto_bs(item, "encoded") or desc
        else:
            titulo_raw     = _texto_et(item, "title")
            enlace         = _texto_et(item, "link") or _texto_et(item, "guid")
            fecha_raw      = _texto_et(item, "pubDate")
            desc           = _texto_et(item, "description")
            contenido_full = (_texto_et(item, f"{{{NS_CONTENT}}}encoded") or desc)

        titulo    = limpiar_html(titulo_raw)
        contenido = limpiar_html(contenido_full)
        enlace    = (enlace or "").strip()
        fecha_dt  = parsear_fecha_rss(fecha_raw)
        fecha_str = fecha_dt.strftime("%Y-%m-%dT%H:%M:%S") if fecha_dt else ""

        if not titulo or not enlace:
            continue
        if fecha_dt and not en_rango(fecha_dt, ini_dt, fin_dt):
            continue
        if not _cumple_palabras_clave(titulo, contenido, palabras_norm):
            continue
        if not _cumple_filtro_ocupacion(titulo, contenido, ocup_norm):
            continue

        noticias.append(Noticia(
            titulo=titulo, fecha=fecha_str, enlace=enlace,
            contenido=contenido, medios=[nombre],
            pais=pais, metodo="rss", _fecha_dt=fecha_dt,
        ))

    return noticias


def obtener_de_periodico(periodico: Dict,
                          terminos: List[str],
                          palabras_norm: List[str],
                          fecha_ini: str,
                          fecha_fin: str,
                          ocup_norm: List[str]) -> List[Noticia]:
    nombre = periodico["nombre"]
    pais   = periodico["pais"]
    print(f"\n  [{pais}] {nombre}")

    ini_dt = parsear_iso(f"{fecha_ini}T00:00:00") or datetime.min
    fin_dt = parsear_iso(f"{fecha_fin}T23:59:59") or datetime.max

    print("    Probando API WordPress...")
    if probar_wp_api(periodico["wp"]):
        print(f"    API OK. Buscando {len(terminos)} termino(s)...")
        resultado = obtener_via_wp(
            periodico, terminos, palabras_norm, fecha_ini, fecha_fin, ocup_norm)
        print(f"    -> {len(resultado)} noticias (via API, cobertura 2022+)")
        return resultado

    print("    Sin API. Usando RSS (solo contenido reciente)...")
    resultado = obtener_via_rss(
        periodico, palabras_norm, ocup_norm, ini_dt, fin_dt)
    print(f"    -> {len(resultado)} noticias (via RSS)")
    return resultado

# ═══════════════════════════════════════════════════════════════════
# 5. DEDUPLICACIÓN
# ═══════════════════════════════════════════════════════════════════

def deduplicar(noticias: List[Noticia]) -> Tuple[List[Noticia], int]:
    if len(noticias) <= 1:
        return noticias, 0

    indice: Dict[str, List[int]] = {}
    for i, n in enumerate(noticias):
        for tok in set(normalizar_texto(n.titulo).split()):
            if len(tok) > 4:
                indice.setdefault(tok, []).append(i)

    eliminados: set = set()
    for i, a in enumerate(noticias):
        if i in eliminados:
            continue
        candidatos: set = set()
        for tok in set(normalizar_texto(a.titulo).split()):
            if len(tok) > 4:
                candidatos.update(indice.get(tok, []))
        for j in candidatos:
            if j <= i or j in eliminados:
                continue
            ratio = difflib.SequenceMatcher(
                None,
                normalizar_texto(a.titulo),
                normalizar_texto(noticias[j].titulo),
            ).ratio()
            if ratio >= UMBRAL_SIMILITUD:
                eliminados.add(j)
                for m in noticias[j].medios:
                    if m not in a.medios:
                        a.medios.append(m)

    unicas = [n for i, n in enumerate(noticias) if i not in eliminados]
    return unicas, len(eliminados)

# ═══════════════════════════════════════════════════════════════════
# 6. GENERACIÓN DE PDF
# ═══════════════════════════════════════════════════════════════════

def guardar_pdf_ca(noticias: List[Noticia],
                   palabras_clave: str,
                   ocupacion: str,
                   ruta: str = "noticias_centroamerica.pdf"):
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.lib import colors
        from reportlab.platypus import (SimpleDocTemplate, Paragraph,
                                        Spacer, HRFlowable, Table, TableStyle)
    except ImportError:
        print("  [AVISO] reportlab no instalado. Ejecuta: pip install reportlab")
        return

    AZUL_TITULO = colors.HexColor("#0b2d6e")
    GRIS_TEXTO  = colors.HexColor("#444444")
    GRIS_LINEA  = colors.HexColor("#cccccc")
    BLANCO      = colors.white
    ANCHO_UTIL  = A4[0] - 4*cm

    estilos = getSampleStyleSheet()

    def esc(s: str) -> str:
        return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    estilo_titulo = ParagraphStyle("t", parent=estilos["Normal"],
        fontSize=10.5, leading=14, textColor=AZUL_TITULO,
        fontName="Helvetica-Bold", spaceAfter=3)
    estilo_enlace = ParagraphStyle("e", parent=estilos["Normal"],
        fontSize=7, textColor=GRIS_TEXTO, spaceAfter=3)
    estilo_cuerpo = ParagraphStyle("c", parent=estilos["Normal"],
        fontSize=8.5, leading=12, textColor=colors.black, spaceAfter=4)

    doc = SimpleDocTemplate(ruta, pagesize=A4,
        leftMargin=2*cm, rightMargin=2*cm,
        topMargin=2*cm, bottomMargin=2*cm,
        title="Muertes Ocupacionales — Centroamerica")

    elementos = []

    # --- Portada -------------------------------------------------------
    elementos.append(Paragraph("MUERTES Y ACCIDENTES OCUPACIONALES",
        ParagraphStyle("h1", parent=estilos["Title"],
                       fontSize=18, textColor=AZUL_TITULO, spaceAfter=4)))
    elementos.append(Paragraph("CENTROAMÉRICA",
        ParagraphStyle("h2", parent=estilos["Heading1"],
                       fontSize=14, textColor=AZUL_TITULO, spaceAfter=8)))

    resumen_data = [
        ["Palabras clave:", palabras_clave or "—"],
        ["Ocupaciones:",    ocupacion or "Todas"],
        ["Total noticias:", str(len(noticias))],
        ["Generado:",       datetime.now().strftime("%d/%m/%Y  %H:%M")],
    ]
    t_res = Table(resumen_data, colWidths=[4*cm, ANCHO_UTIL - 4*cm])
    t_res.setStyle(TableStyle([
        ("FONTNAME",      (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME",      (1, 0), (1, -1), "Helvetica"),
        ("FONTSIZE",      (0, 0), (-1, -1), 9),
        ("TEXTCOLOR",     (0, 0), (0, -1), AZUL_TITULO),
        ("TEXTCOLOR",     (1, 0), (1, -1), colors.black),
        ("TOPPADDING",    (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    elementos.append(t_res)
    elementos.append(Spacer(1, 8))
    elementos.append(HRFlowable(width="100%", thickness=2, color=AZUL_TITULO))
    elementos.append(Spacer(1, 12))

    # --- Noticias por pais --------------------------------------------
    paises_orden = ["Guatemala", "El Salvador", "Nicaragua",
                    "Costa Rica", "Panama", "Belice"]
    por_pais: Dict[str, List[Noticia]] = {}
    for n in noticias:
        por_pais.setdefault(n.pais, []).append(n)

    contador = 0
    for pais in paises_orden:
        lista = por_pais.get(pais, [])
        if not lista:
            continue

        color_pais = colors.HexColor(COLORES_PAIS.get(pais, "#1a3a6b"))

        # Encabezado de seccion por pais
        t_pais = Table(
            [[f"  {pais.upper()}   —   {len(lista)} noticia(s)"]],
            colWidths=[ANCHO_UTIL]
        )
        t_pais.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, -1), color_pais),
            ("TEXTCOLOR",     (0, 0), (-1, -1), BLANCO),
            ("FONTNAME",      (0, 0), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE",      (0, 0), (-1, -1), 12),
            ("TOPPADDING",    (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("LEFTPADDING",   (0, 0), (-1, -1), 10),
        ]))
        elementos.append(t_pais)
        elementos.append(Spacer(1, 6))

        for n in lista:
            contador += 1
            fuente  = " / ".join(n.medios)
            fecha_f = fmt_fecha(n.fecha)
            lbl     = "API" if n.metodo == "wp" else "RSS"

            # Barra por articulo
            barra = Table(
                [[f"N° {contador}", fecha_f, f"{fuente}  [{lbl}]"]],
                colWidths=[1.8*cm, 4*cm, ANCHO_UTIL - 5.8*cm]
            )
            barra.setStyle(TableStyle([
                ("BACKGROUND",    (0, 0), (-1, -1), color_pais),
                ("TEXTCOLOR",     (0, 0), (-1, -1), BLANCO),
                ("FONTNAME",      (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE",      (0, 0), (-1, -1), 8.5),
                ("ALIGN",         (0, 0), (0,  0),  "CENTER"),
                ("ALIGN",         (1, 0), (1,  0),  "CENTER"),
                ("ALIGN",         (2, 0), (2,  0),  "RIGHT"),
                ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING",    (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING",   (0, 0), (-1, -1), 5),
                ("RIGHTPADDING",  (0, 0), (-1, -1), 5),
            ]))
            elementos.append(barra)
            elementos.append(Paragraph(esc(n.titulo), estilo_titulo))
            elementos.append(Paragraph(
                f"<link href='{esc(n.enlace)}'>{esc(n.enlace)}</link>",
                estilo_enlace))
            cuerpo = n.contenido[:1000] + ("..." if len(n.contenido) > 1000 else "")
            if cuerpo:
                elementos.append(Paragraph(esc(cuerpo), estilo_cuerpo))
            elementos.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_LINEA))
            elementos.append(Spacer(1, 6))

        elementos.append(Spacer(1, 10))

    try:
        doc.build(elementos)
        print(f"  PDF -> {ruta}")
    except Exception as e:
        print(f"  [ERROR PDF] {e}")

# ═══════════════════════════════════════════════════════════════════
# 7. FLUJO PRINCIPAL
# ═══════════════════════════════════════════════════════════════════

def ejecutar_ca(palabras_clave: str,
                fecha_ini: str = FECHA_INICIO,
                fecha_fin: str = FECHA_FIN,
                ocupacion: str = "") -> List[Noticia]:

    print("=" * 64)
    print("SCRAPER CENTROAMERICA — Muertes Ocupacionales")
    print(f"Palabras clave : {palabras_clave}")
    print(f"Rango          : {fecha_ini} a {fecha_fin}")
    print(f"Ocupaciones    : {ocupacion or '(todas)'}")
    print("=" * 64)

    claves    = [c.strip() for c in palabras_clave.split(",") if c.strip()]
    ocups     = [o.strip() for o in ocupacion.split(",") if o.strip()]
    ocup_norm = [normalizar_texto(o) for o in ocups]
    palabras_norm = [normalizar_texto(c) for c in claves]

    # Terminos combinados para WP API (keyword + ocupacion)
    terminos: List[str] = []
    if ocups:
        for clave in claves:
            for ocup in ocups:
                terminos.append(f"{clave} {ocup}")
    else:
        terminos = list(claves)
    terminos = list(dict.fromkeys(terminos))

    print(f"\n{len(terminos)} terminos de busqueda | {len(PERIODICOS)} periodicos\n")

    todas: List[Noticia] = []
    for periodico in PERIODICOS:
        try:
            resultado = obtener_de_periodico(
                periodico, terminos, palabras_norm,
                fecha_ini, fecha_fin, ocup_norm)
            todas.extend(resultado)
        except Exception as e:
            print(f"  [ERROR] {periodico['nombre']}: {e}")

    print(f"\nTotal bruto: {len(todas)} noticias")

    unicas, eliminadas = deduplicar(todas)
    unicas.sort(key=lambda n: n._fecha_dt or datetime.min, reverse=True)

    print(f"Duplicadas eliminadas: {eliminadas}")
    print(f"Noticias unicas: {len(unicas)}")

    # Exportar PDF
    carpeta = os.path.join(os.path.dirname(os.path.abspath(__file__)), CARPETA_SALIDA)
    os.makedirs(carpeta, exist_ok=True)
    ruta_pdf = os.path.join(carpeta, "noticias_centroamerica.pdf")
    guardar_pdf_ca(unicas, palabras_clave, ocupacion, ruta_pdf)

    # Resumen por pais
    print("\n" + "=" * 64)
    print("RESUMEN POR PAIS")
    print("=" * 64)
    por_pais: Dict[str, int] = {}
    for n in unicas:
        por_pais[n.pais] = por_pais.get(n.pais, 0) + 1
    for pais in ["Guatemala", "El Salvador", "Nicaragua",
                 "Costa Rica", "Panama", "Belice"]:
        cnt = por_pais.get(pais, 0)
        if cnt:
            print(f"  {pais:22s}: {cnt:4d} noticias")
    print(f"  {'TOTAL':22s}: {len(unicas):4d} noticias")
    if unicas:
        fs = [n._fecha_dt for n in unicas if n._fecha_dt]
        if fs:
            print(f"  Rango real cubierto : {min(fs).date()} -> {max(fs).date()}")
    print("=" * 64)

    return unicas

# ═══════════════════════════════════════════════════════════════════
# 8. ENTRADA
# ═══════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 2:
        termino = sys.argv[1]
        fecha_i = sys.argv[2] if len(sys.argv) > 2 else FECHA_INICIO
        fecha_f = sys.argv[3] if len(sys.argv) > 3 else FECHA_FIN
        ocup    = sys.argv[4] if len(sys.argv) > 4 else ""
    else:
        print("=" * 64)
        print("  SCRAPER CENTROAMERICA — Muertes Ocupacionales")
        print("=" * 64)
        termino = input(
            "\nPalabra(s) clave (ej: muerto,asesinado,accidente,choque): "
        ).strip()
        ini = input(f"Fecha inicio (AAAA-MM-DD) [Enter = {FECHA_INICIO}]: ").strip()
        fin = input(f"Fecha fin    (AAAA-MM-DD) [Enter = {FECHA_FIN}]: ").strip()
        print("\nOcupaciones (Enter para no filtrar)")
        print("  Ej: taxista,trailero,camionero,motorista,guardia,obrero")
        ocup = input("Ocupacion(es): ").strip()
        fecha_i = ini or FECHA_INICIO
        fecha_f = fin or FECHA_FIN

    ejecutar_ca(termino, fecha_i, fecha_f, ocup)
