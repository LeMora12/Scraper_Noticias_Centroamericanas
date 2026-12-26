# -*- coding: utf-8 -*-
"""
====================================================================
 Scraper de Noticias de Honduras  ·  La Prensa + La Tribuna
====================================================================

Descarga noticias de La Prensa y La Tribuna filtradas por palabra
clave, rango de fechas y ciudad, elimina duplicados, las ordena
cronologicamente y las exporta a PDF.

----------------------------------------------------------------
 Cobertura por fuente:
----------------------------------------------------------------
 * LA PRENSA  -> Megasitemap cubre hasta feb-2022. Mas noticias
   recientes no estan disponibles via sitemap.
   Estrategia: megasitemap -> filtro por slug -> descarga articulo
   -> extraccion JSON-LD (schema.org NewsArticle).

 * LA TRIBUNA -> API WordPress publica. Cubre desde 2024-01-01.
   Estrategia: API con search/after/before + paginacion.

Dependencias:
    pip install requests beautifulsoup4 reportlab
--------------------------------------------------------------------
"""

import html
import json
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field, asdict
from datetime import datetime
from difflib import SequenceMatcher
from typing import List, Optional, Tuple

# pip install requests beautifulsoup4
import requests
from bs4 import BeautifulSoup


# ====================================================================
# 1. CONFIGURACION
# ====================================================================

# Capitales departamentales de Honduras (para el menu de seleccion)
CAPITALES_HONDURAS = {
    "1":  "Tegucigalpa",
    "2":  "San Pedro Sula",
    "3":  "La Ceiba",
    "4":  "Comayagua",
    "5":  "Santa Rosa de Copan",
    "6":  "Choluteca",
    "7":  "Juticalpa",
    "8":  "La Paz",
    "9":  "La Esperanza",
    "10": "Gracias",
    "11": "Nacaome",
    "12": "Santa Barbara",
    "13": "Yoro",
    "14": "Trujillo",
    "15": "Danli",
    "16": "Nueva Ocotepeque",
    "17": "Puerto Lempira",
    "18": "Roatan",
    "0":  "",   # Sin filtro de ciudad
}

# --- Carpeta donde se guardan los resultados -----------------------
# Se crea automaticamente (junto al script) si no existe.
CARPETA_SALIDA = "Noticias_Filtradas"

# --- Rango de fechas a filtrar (YYYY-MM-DD) ------------------------
FECHA_INICIO = "2022-01-01"
FECHA_FIN    = "2025-12-31"

# --- La Tribuna (API WordPress) ------------------------------------
API_TRIBUNA = "https://www.latribuna.hn/wp-json/wp/v2/posts"
TRIBUNA_DISPONIBLE_DESDE = "2024-01-01"
PER_PAGE   = 100
MAX_PAGINAS = 50

# --- La Prensa (sitemaps + articulo) -------------------------------
LP_MEGASITEMAP = "https://www.laprensa.hn/megasitemap.xml"
MAX_SITEMAPS_LP   = 57    # cuantos sub-sitemaps escanear (cada uno ~16k URLs)
MAX_ARTICULOS_LP  = 400   # tope de articulos a descargar (cortesia/velocidad)
PAUSA_LP          = 0.4  # segundos entre descargas de articulos (no saturar)

# --- Comunes -------------------------------------------------------
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-HN,es;q=0.9,en;q=0.8",
}
TIMEOUT = 25
UMBRAL_SIMILITUD = 0.85  # similitud de titulo >= 85% => duplicada


# ====================================================================
# 2. MODELO DE DATOS
# ====================================================================

@dataclass
class Noticia:
    titulo: str
    fecha: Optional[str]                 # ISO 8601 o None
    enlace: str
    contenido: str
    medios: List[str] = field(default_factory=list)
    _fecha_dt: Optional[datetime] = None  # helper interno para ordenar

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("_fecha_dt", None)
        return d


# ====================================================================
# 3. UTILIDADES DE TEXTO Y FECHAS
# ====================================================================

def normalizar_texto(texto: str) -> str:
    """Minusculas, sin acentos, sin signos, espacios colapsados."""
    if not texto:
        return ""
    texto = texto.lower().strip()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    texto = re.sub(r"[^a-z0-9\s]", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def limpiar_html(fragmento: str) -> str:
    """HTML -> texto plano legible, decodificando entidades."""
    if not fragmento:
        return ""
    texto = BeautifulSoup(fragmento, "html.parser").get_text(" ")
    texto = html.unescape(texto)
    return re.sub(r"\s+", " ", texto).strip()


def similitud(a: str, b: str) -> float:
    """Similitud 0..1 entre dos textos (sobre forma normalizada)."""
    return SequenceMatcher(None, normalizar_texto(a), normalizar_texto(b)).ratio()


def parsear_iso(valor: Optional[str]) -> Optional[datetime]:
    """Convierte un string ISO (con o sin zona horaria) a datetime naive."""
    if not valor:
        return None
    try:
        dt = datetime.fromisoformat(valor)
        # Quitamos tzinfo para poder comparar/ordenar de forma homogenea.
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def en_rango(dt: Optional[datetime],
             ini: datetime, fin: datetime) -> bool:
    """True si dt cae dentro del rango [ini, fin]."""
    return dt is not None and ini <= dt <= fin


# ====================================================================
# 4. LA TRIBUNA  ·  API WordPress
# ====================================================================

def _cumple_filtro_ocupacion(titulo: str, contenido: str,
                             ocupaciones_norm: List[str]) -> bool:
    """True si el articulo menciona al menos una de las ocupaciones."""
    if not ocupaciones_norm:
        return True
    texto = normalizar_texto(titulo) + " " + normalizar_texto(contenido)
    return any(oc in texto for oc in ocupaciones_norm)


def obtener_de_tribuna(palabras_clave: str,
                       fecha_inicio: str,
                       fecha_fin: str,
                       filtro_ciudad: str = "",
                       filtro_ocupacion: str = "") -> List[Noticia]:
    """Consulta la API de La Tribuna para cada palabra clave separada
    por coma. Aplica filtro de ciudad en post-proceso."""
    print("- La Tribuna (API WordPress)...")
    if fecha_inicio < TRIBUNA_DISPONIBLE_DESDE:
        print(f"  [AVISO] La API solo tiene datos desde {TRIBUNA_DISPONIBLE_DESDE}.")

    claves    = [c.strip() for c in palabras_clave.split(",") if c.strip()]
    ocups     = [o.strip() for o in filtro_ocupacion.split(",") if o.strip()]
    filtro_norm = normalizar_texto(filtro_ciudad)
    ocup_norm   = [normalizar_texto(o) for o in ocups]
    noticias: List[Noticia] = []
    urls_vistas: set = set()

    # Construir combinaciones de busqueda para el API:
    # Si hay ciudad y/u ocupaciones, buscamos "keyword ciudad ocupacion"
    # directamente en el API para que filtre desde el servidor.
    terminos_busqueda = []
    if ocups:
        for clave in claves:
            for ocup in ocups:
                base = f"{clave} {ocup}"
                if filtro_ciudad:
                    base += f" {filtro_ciudad}"
                terminos_busqueda.append(base)
    else:
        for clave in claves:
            base = clave
            if filtro_ciudad:
                base += f" {filtro_ciudad}"
            terminos_busqueda.append(base)

    # Eliminar terminos duplicados
    terminos_busqueda = list(dict.fromkeys(terminos_busqueda))
    print(f"  {len(terminos_busqueda)} combinaciones de busqueda.")

    for termino in terminos_busqueda:
        print(f"  Buscando '{termino}'...")
        params_base = {
            "search":   termino,
            "after":    f"{fecha_inicio}T00:00:00",
            "before":   f"{fecha_fin}T23:59:59",
            "per_page": PER_PAGE,
            "orderby":  "date",
            "order":    "desc",
            "_fields":  "title,date,link,excerpt,content",
        }
        pagina, total_paginas = 1, None

        while pagina <= MAX_PAGINAS:
            try:
                r = requests.get(API_TRIBUNA, headers=HEADERS,
                                 params=dict(params_base, page=pagina),
                                 timeout=TIMEOUT)
            except requests.RequestException as e:
                print(f"  [ERROR] Red en pagina {pagina}: {e}")
                break

            if r.status_code == 400 and pagina > 1:
                break
            if r.status_code != 200:
                print(f"  [ERROR] HTTP {r.status_code}")
                break

            if total_paginas is None:
                total = r.headers.get("X-WP-Total", "?")
                total_paginas = int(r.headers.get("X-WP-TotalPages", 0) or 0)
                print(f"  '{termino}': {total} noticias ({total_paginas} paginas).")
                if total_paginas == 0:
                    break

            try:
                lote = r.json()
            except ValueError:
                break
            if not isinstance(lote, list) or not lote:
                break

            for item in lote:
                titulo = limpiar_html(item.get("title", {}).get("rendered", ""))
                enlace = (item.get("link") or "").strip()
                if not titulo or not enlace:
                    continue
                if enlace in urls_vistas:
                    continue
                cuerpo = (item.get("content", {}).get("rendered", "")
                          or item.get("excerpt", {}).get("rendered", ""))
                contenido = limpiar_html(cuerpo)

                # Filtro de ciudad en titulo o contenido
                if filtro_norm:
                    if (filtro_norm not in normalizar_texto(titulo) and
                            filtro_norm not in normalizar_texto(contenido)):
                        continue
                # Filtro de ocupacion en titulo o contenido
                if not _cumple_filtro_ocupacion(titulo, contenido, ocup_norm):
                    continue

                fecha_str = item.get("date")
                urls_vistas.add(enlace)
                noticias.append(Noticia(
                    titulo=titulo,
                    fecha=fecha_str,
                    enlace=enlace,
                    contenido=contenido,
                    medios=["La Tribuna"],
                    _fecha_dt=parsear_iso(fecha_str),
                ))

            if total_paginas and pagina >= total_paginas:
                break
            pagina += 1

    print(f"  -> {len(noticias)} noticias de La Tribuna.")
    return noticias


# ====================================================================
# 5. LA PRENSA  ·  Sitemaps + extraccion por articulo (JSON-LD)
# ====================================================================

def _listar_subsitemaps_lp() -> List[str]:
    """Devuelve las URLs de los sub-sitemaps de La Prensa."""
    try:
        r = requests.get(LP_MEGASITEMAP, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException as e:
        print(f"  [ERROR] No se pudo leer el megasitemap: {e}")
        return []
    return re.findall(r"<loc>([^<]+\.xml[^<]*)</loc>", r.text)


def _urls_que_coinciden(sub_url: str, claves_norm: List[str]) -> List[str]:
    """Descarga un sub-sitemap y devuelve las URLs cuyo slug contiene
    al menos una de las claves (comparacion normalizada)."""
    try:
        r = requests.get(sub_url, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException as e:
        print(f"  [AVISO] Fallo sub-sitemap {sub_url}: {e}")
        return []
    coincidencias = []
    for url in re.findall(r"<loc>([^<]+)</loc>", r.text):
        slug = normalizar_texto(url.rsplit("/", 1)[-1].replace("-", " "))
        if any(clave in slug for clave in claves_norm):
            coincidencias.append(url)
    return coincidencias


def _extraer_articulo_lp(url: str) -> Optional[Noticia]:
    """Descarga un articulo de La Prensa y extrae titulo, fecha y
    contenido desde su JSON-LD (schema.org NewsArticle)."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException:
        return None

    # La Prensa entrega UTF-8 pero a veces sin charset en las cabeceras;
    # forzamos UTF-8 para evitar mojibake (economÃ­a en vez de economia).
    r.encoding = "utf-8"
    soup = BeautifulSoup(r.text, "html.parser")
    titulo = fecha = cuerpo = None

    # 1) JSON-LD es la fuente mas fiable.
    for sc in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(sc.string or "{}")
        except (ValueError, TypeError):
            continue
        for o in (data if isinstance(data, list) else [data]):
            if isinstance(o, dict) and o.get("@type") in ("NewsArticle", "Article"):
                titulo = o.get("headline") or titulo
                fecha = o.get("datePublished") or fecha
                cuerpo = o.get("articleBody") or cuerpo

    # 2) Respaldo con etiquetas meta si faltara algo.
    if not titulo:
        m = soup.find("meta", property="og:title")
        titulo = m["content"] if m and m.get("content") else None
    if not cuerpo:
        m = soup.find("meta", property="og:description")
        cuerpo = m["content"] if m and m.get("content") else ""

    if not titulo:
        return None
    return Noticia(
        titulo=limpiar_html(titulo),
        fecha=fecha,
        enlace=url,
        contenido=limpiar_html(cuerpo),
        medios=["La Prensa"],
        _fecha_dt=parsear_iso(fecha),
    )


def obtener_de_prensa(palabra_clave: str,
                      ini_dt: datetime, fin_dt: datetime,
                      filtro_titulo: str = "",
                      filtro_ocupacion: str = "") -> List[Noticia]:
    """Pipeline de La Prensa: sitemaps -> filtro por slug -> descarga
    de articulos -> filtro por fecha (y opcionalmente por ciudad/ocupacion).
    Acepta varias palabras clave separadas por coma."""
    print("- La Prensa (sitemaps + articulos)...")
    claves_norm = [normalizar_texto(c) for c in palabra_clave.split(",") if c.strip()]
    filtro_norm  = normalizar_texto(filtro_titulo)
    ocup_norm    = [normalizar_texto(o) for o in filtro_ocupacion.split(",") if o.strip()]

    subs = _listar_subsitemaps_lp()
    if not subs:
        return []
    # Los sitemaps mas recientes (2022+) estan al final de la lista.
    # Invertimos para escanear primero el contenido mas nuevo.
    subs = list(reversed(subs))[:MAX_SITEMAPS_LP]
    print(f"  Escaneando {len(subs)} sub-sitemaps (del mas reciente al mas antiguo)...")
    print(f"  Claves en URL: {' | '.join(claves_norm)}")

    # Recolectar URLs candidatas de TODOS los sitemaps (sin corte anticipado).
    candidatas: List[str] = []
    for sub in subs:
        nuevas = _urls_que_coinciden(sub, claves_norm)
        candidatas.extend(nuevas)

    # Quitar duplicados de URL conservando el orden (mas reciente primero).
    vistas, unicas_urls = set(), []
    for u in candidatas:
        if u not in vistas:
            vistas.add(u)
            unicas_urls.append(u)

    unicas_urls = unicas_urls[:MAX_ARTICULOS_LP]
    print(f"  {len(unicas_urls)} articulos candidatos. Descargando...")

    # Descargar cada articulo y filtrar por fecha (y ciudad/tema si aplica).
    noticias: List[Noticia] = []
    for i, url in enumerate(unicas_urls, 1):
        n = _extraer_articulo_lp(url)
        if n and en_rango(n._fecha_dt, ini_dt, fin_dt):
            if filtro_norm:
                # Busca el filtro en el titulo, la URL o el contenido del
                # articulo. Muchas noticias de colonias de SPS no mencionan
                # la ciudad en el titulo pero si en el primer parrafo del
                # cuerpo: "San Pedro Sula, Honduras -..."
                en_titulo    = filtro_norm in normalizar_texto(n.titulo)
                en_url       = filtro_norm in normalizar_texto(url)
                en_contenido = filtro_norm in normalizar_texto(n.contenido)
                if not en_titulo and not en_url and not en_contenido:
                    continue
            # Filtro de ocupacion
            if not _cumple_filtro_ocupacion(n.titulo, n.contenido, ocup_norm):
                continue
            noticias.append(n)
        if i % 20 == 0:
            print(f"    {i}/{len(unicas_urls)} procesados...")
        time.sleep(PAUSA_LP)  # cortesia: no saturar el servidor

    print(f"  -> {len(noticias)} noticias de La Prensa dentro del rango.")
    return noticias


# ====================================================================
# 5. DESDUPLICACION
# ====================================================================

def desduplicar(noticias: List[Noticia],
                umbral: float = UMBRAL_SIMILITUD) -> Tuple[List[Noticia], int]:
    """Elimina duplicados por URL identica, titulo identico o similitud
    de titulo >= umbral. Al fusionar conserva el contenido mas largo.

    Optimizaciones para que sea rapido con miles de noticias:
      * Cada titulo se normaliza UNA sola vez (no en cada comparacion).
      * Antes del calculo costoso (ratio) se aplican filtros baratos:
        - descarte por diferencia de longitud,
        - real_quick_ratio() y quick_ratio() como cotas superiores.
      * Muestra progreso para que no parezca congelado.
    """
    from collections import defaultdict

    unicas: List[Noticia] = []
    titulos_norm: List[str] = []      # titulo normalizado de cada unica (paralelo)
    indice = defaultdict(list)        # palabra -> posiciones en 'unicas' que la contienen
    urls_vistas = set()
    eliminadas = 0
    total = len(noticias)
    print(f"Eliminando duplicados entre {total} noticias...")

    def tokens_de(texto: str) -> set:
        # Palabras de mas de 3 letras (las cortas no discriminan).
        return {w for w in texto.split() if len(w) > 3}

    for idx, n in enumerate(noticias, 1):
        if idx % 500 == 0:
            print(f"  ...deduplicando {idx}/{total}")

        url_norm = n.enlace.rstrip("/").lower()
        if url_norm in urls_vistas:
            eliminadas += 1
            continue

        t_norm = normalizar_texto(n.titulo)
        toks = tokens_de(t_norm)
        la = len(t_norm)
        sm = SequenceMatcher()
        sm.set_seq2(t_norm)               # seq2 fijo => quick_ratio cacheado

        # Solo comparamos contra las unicas que comparten alguna palabra
        # relevante (dos titulos ~iguales comparten varias). Esto evita
        # el O(n^2) total cuando el vocabulario es amplio (noticias reales).
        candidatos = set()
        for tk in toks:
            candidatos.update(indice[tk])

        duplicada_de = None
        for pos in candidatos:
            u_norm = titulos_norm[pos]
            lb = len(u_norm)
            # Filtro por longitud: si difieren mucho, no pueden ser duplicados.
            if la and lb and min(la, lb) / max(la, lb) < umbral:
                continue
            sm.set_seq1(u_norm)
            # Cotas superiores baratas antes del calculo real.
            if sm.real_quick_ratio() < umbral or sm.quick_ratio() < umbral:
                continue
            if sm.ratio() >= umbral:
                duplicada_de = unicas[pos]
                break

        if duplicada_de is not None:
            eliminadas += 1
            for m in n.medios:
                if m not in duplicada_de.medios:
                    duplicada_de.medios.append(m)
            if len(n.contenido) > len(duplicada_de.contenido):
                duplicada_de.contenido = n.contenido
            continue

        # Es nueva: la agregamos e indexamos sus palabras.
        urls_vistas.add(url_norm)
        pos_nueva = len(unicas)
        unicas.append(n)
        titulos_norm.append(t_norm)
        for tk in toks:
            indice[tk].append(pos_nueva)

    return unicas, eliminadas


# ====================================================================
# 6. ORDEN Y EXPORTACION (PDF)
# ====================================================================

def ordenar_cronologicamente(noticias: List[Noticia]) -> List[Noticia]:
    return sorted(noticias,
                  key=lambda n: n._fecha_dt or datetime.min,
                  reverse=True)


def guardar_pdf(noticias: List[Noticia], palabra_clave: str,
                filtro_ciudad: str = "", filtro_ocupacion: str = "",
                ruta="noticias_filtradas.pdf"):
    """Genera un PDF con todas las noticias usando reportlab (Platypus)."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.lib import colors
        from reportlab.platypus import (SimpleDocTemplate, Paragraph,
                                        Spacer, HRFlowable, Table, TableStyle)
    except ImportError:
        print("  [AVISO] reportlab no instalado; se omite el PDF. "
              "Instala con: pip install reportlab")
        return

    AZUL       = colors.HexColor("#0b3d91")
    VERDE      = colors.HexColor("#0e6655")
    GRIS_TEXTO = colors.HexColor("#555555")
    GRIS_LINEA = colors.HexColor("#cccccc")
    BLANCO     = colors.white

    estilos = getSampleStyleSheet()
    ancho_util = A4[0] - 4*cm  # 17 cm aprox

    estilo_titulo = ParagraphStyle("t", parent=estilos["Normal"],
        fontSize=11, leading=15, textColor=AZUL,
        fontName="Helvetica-Bold", spaceAfter=4, spaceBefore=0)
    estilo_enlace = ParagraphStyle("e", parent=estilos["Normal"],
        fontSize=7.5, textColor=GRIS_TEXTO, spaceAfter=3)
    estilo_cuerpo = ParagraphStyle("c", parent=estilos["Normal"],
        fontSize=9, leading=13, textColor=colors.black, spaceAfter=4)
    estilo_portada_sub = ParagraphStyle("ps", parent=estilos["Normal"],
        fontSize=9, textColor=GRIS_TEXTO, spaceAfter=2)

    def esc(s: str) -> str:
        return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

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

    doc = SimpleDocTemplate(ruta, pagesize=A4,
                            leftMargin=2*cm, rightMargin=2*cm,
                            topMargin=2*cm, bottomMargin=2*cm,
                            title="Noticias filtradas — Muertes ocupacionales Honduras")
    elementos = []

    # ---- Portada -------------------------------------------------------
    elementos.append(Paragraph(
        "MUERTES Y ACCIDENTES OCUPACIONALES — HONDURAS",
        ParagraphStyle("h", parent=estilos["Title"],
                       fontSize=16, textColor=AZUL, spaceAfter=6)))
    elementos.append(Paragraph(
        "La Prensa &nbsp;|&nbsp; La Tribuna", estilos["Heading3"]))
    elementos.append(Spacer(1, 4))

    resumen_data = [
        ["Palabras clave:", palabra_clave or "—"],
        ["Ciudad / zona:",  filtro_ciudad or "Todo Honduras"],
        ["Ocupaciones:",    filtro_ocupacion or "Todas"],
        ["Total noticias:", str(len(noticias))],
        ["Generado:",       datetime.now().strftime("%d/%m/%Y  %H:%M")],
    ]
    t_resumen = Table(resumen_data, colWidths=[4*cm, ancho_util - 4*cm])
    t_resumen.setStyle(TableStyle([
        ("FONTNAME",      (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME",      (1, 0), (1, -1), "Helvetica"),
        ("FONTSIZE",      (0, 0), (-1, -1), 9),
        ("TEXTCOLOR",     (0, 0), (0, -1), AZUL),
        ("TEXTCOLOR",     (1, 0), (1, -1), colors.black),
        ("TOPPADDING",    (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("VALIGN",        (0, 0), (-1, -1), "TOP"),
    ]))
    elementos.append(t_resumen)
    elementos.append(Spacer(1, 6))
    elementos.append(HRFlowable(width="100%", thickness=2, color=AZUL))
    elementos.append(Spacer(1, 10))

    # ---- Listado de noticias ------------------------------------------
    for i, n in enumerate(noticias, 1):
        fuente   = " / ".join(n.medios)
        fecha_f  = fmt_fecha(n.fecha)
        color_barra = VERDE if "La Tribuna" in fuente else AZUL

        # Barra de encabezado: N° | FECHA | FUENTE
        encabezado = Table(
            [[f"N° {i}", fecha_f, fuente.upper()]],
            colWidths=[1.8*cm, 4*cm, ancho_util - 5.8*cm]
        )
        encabezado.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, -1), color_barra),
            ("TEXTCOLOR",     (0, 0), (-1, -1), BLANCO),
            ("FONTNAME",      (0, 0), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE",      (0, 0), (-1, -1), 9),
            ("ALIGN",         (0, 0), (0,  0),  "CENTER"),
            ("ALIGN",         (1, 0), (1,  0),  "CENTER"),
            ("ALIGN",         (2, 0), (2,  0),  "RIGHT"),
            ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING",    (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING",   (0, 0), (-1, -1), 6),
            ("RIGHTPADDING",  (0, 0), (-1, -1), 6),
        ]))
        elementos.append(encabezado)

        # Titulo del articulo
        elementos.append(Paragraph(esc(n.titulo), estilo_titulo))

        # Enlace
        elementos.append(Paragraph(
            f"<link href='{esc(n.enlace)}'>{esc(n.enlace)}</link>",
            estilo_enlace))

        # Contenido (primeros 1 000 caracteres)
        cuerpo = n.contenido[:1000] + ("..." if len(n.contenido) > 1000 else "")
        if cuerpo:
            elementos.append(Paragraph(esc(cuerpo), estilo_cuerpo))

        elementos.append(HRFlowable(width="100%", thickness=0.5, color=GRIS_LINEA))
        elementos.append(Spacer(1, 8))

    try:
        doc.build(elementos)
        print(f"  PDF   -> {ruta}")
    except Exception as e:
        print(f"  [ERROR] No se pudo generar el PDF: {e}")


# ====================================================================
# 7. FLUJO PRINCIPAL
# ====================================================================

def ejecutar(palabra_clave: str,
             fecha_inicio: str = FECHA_INICIO,
             fecha_fin: str = FECHA_FIN,
             filtro_titulo: str = "",
             filtro_ocupacion: str = "") -> List[Noticia]:

    print("=" * 64)
    print(f"Busqueda: '{palabra_clave}'  |  Rango: {fecha_inicio} a {fecha_fin}")
    if filtro_titulo:
        print(f"Ciudad: '{filtro_titulo}'")
    if filtro_ocupacion:
        print(f"Ocupacion: '{filtro_ocupacion}'")
    print("=" * 64)

    ini_dt = parsear_iso(f"{fecha_inicio}T00:00:00") or datetime.min
    fin_dt = parsear_iso(f"{fecha_fin}T23:59:59") or datetime.max

    # 1) Recolectar de ambos medios.
    todas: List[Noticia] = []
    try:
        todas.extend(obtener_de_tribuna(palabra_clave, fecha_inicio, fecha_fin,
                                        filtro_titulo, filtro_ocupacion))
    except Exception as e:
        print(f"  [ERROR] La Tribuna fallo: {e}")
    try:
        todas.extend(obtener_de_prensa(palabra_clave, ini_dt, fin_dt,
                                       filtro_titulo, filtro_ocupacion))
    except Exception as e:
        print(f"  [ERROR] La Prensa fallo: {e}")

    total_bruto = len(todas)
    print(f"\nTotal recolectado: {total_bruto}")

    # 2) Desduplicar y ordenar.
    unicas, eliminadas = desduplicar(todas)
    unicas = ordenar_cronologicamente(unicas)

    # 3) Exportar dentro de la carpeta de salida (se crea si no existe).
    #    La anclamos junto al script para que aparezca siempre en el
    #    mismo lugar, sin importar desde donde se ejecute.
    try:
        base_dir = os.path.dirname(os.path.abspath(__file__))
    except NameError:
        base_dir = os.getcwd()
    carpeta = os.path.join(base_dir, CARPETA_SALIDA)
    os.makedirs(carpeta, exist_ok=True)

    print(f"\nExportando resultados en la carpeta '{CARPETA_SALIDA}'...")
    titulo_pdf = palabra_clave + (f" | {filtro_titulo}" if filtro_titulo else "")
    guardar_pdf(unicas, titulo_pdf,
                filtro_ciudad=filtro_titulo,
                filtro_ocupacion=filtro_ocupacion,
                ruta=os.path.join(carpeta, "noticias_filtradas.pdf"))

    # 4) Resumen.
    print("\n" + "=" * 64)
    print("RESUMEN DEL PROCESO")
    print("=" * 64)
    en_ambos = sum(1 for n in unicas if len(n.medios) > 1)
    print(f"  Se encontraron {total_bruto} noticias relevantes.")
    print(f"  Se eliminaron {eliminadas} duplicadas.")
    print(f"  {len(unicas)} guardadas con exito (PDF).")
    if en_ambos:
        print(f"  {en_ambos} aparecieron en ambos medios.")
    if unicas:
        fs = [n._fecha_dt for n in unicas if n._fecha_dt]
        if fs:
            print(f"  Rango real cubierto: {max(fs).date()} -> {min(fs).date()}")
    print(f"  Archivos en la carpeta: {carpeta}")
    print("=" * 64)

    if unicas:
        print("\nTitulares (mas recientes primero):")
        for i, n in enumerate(unicas[:10], 1):
            fecha = n.fecha[:10] if n.fecha else "s/f"
            print(f"  {i}. [{'/'.join(n.medios)}] ({fecha}) {n.titulo}")

    return unicas


# ====================================================================
# 8. PUNTO DE ENTRADA
# ====================================================================
#   python scraper_noticias_honduras.py "economia"
#   python scraper_noticias_honduras.py "economia" 2024-01-01 2025-12-31
# ====================================================================

def seleccionar_ciudad() -> str:
    """Muestra el menu de capitales departamentales y devuelve la elegida."""
    print("\nCiudades disponibles:")
    print("  [0]  Todo Honduras (sin filtro de ciudad)")
    for num, ciudad in CAPITALES_HONDURAS.items():
        if num != "0":
            print(f"  [{num:>2}]  {ciudad}")
    while True:
        opcion = input("\nElige el numero de la ciudad (Enter = Todo Honduras): ").strip()
        if opcion == "" or opcion == "0":
            return ""
        if opcion in CAPITALES_HONDURAS:
            return CAPITALES_HONDURAS[opcion]
        print("  Opcion invalida, intenta de nuevo.")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args:
        termino  = args[0]
        ini      = args[1] if len(args) > 1 else FECHA_INICIO
        fin      = args[2] if len(args) > 2 else FECHA_FIN
        filtro   = args[3] if len(args) > 3 else ""
        ocupacion = args[4] if len(args) > 4 else ""
    else:
        termino = input("Palabra(s) clave a buscar (ej: muerto,asesinado,matan): ").strip()
        ini = input(f"Fecha inicio (AAAA-MM-DD) [Enter = {FECHA_INICIO}]: ").strip()
        fin = input(f"Fecha fin    (AAAA-MM-DD) [Enter = {FECHA_FIN}]: ").strip()
        filtro = seleccionar_ciudad()
        print("\nOcupacion (Enter para no filtrar por ocupacion)")
        print("  Ejemplos: taxista,repartidor,ayudante,conductor,motorista,comerciante,guardia")
        ocupacion = input("Ocupacion(es): ").strip()
        ini = ini or FECHA_INICIO
        fin = fin or FECHA_FIN

    ejecutar(termino, ini, fin, filtro, ocupacion)
