#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
============================================================
 EN MODO SEGURO — EL MOTOR (actualizador de noticias)
============================================================
Este programa se ejecuta TODOS LOS DÍAS, junta las novedades del
mercado asegurador y escribe el archivo `noticias.json`, que la web
(index.html) lee para mostrar las noticias.

Fuentes:
  1) Feeds RSS de portales del seguro  -> lo más confiable.
  2) Páginas de la SSN y la SRT        -> scraping "best-effort"
                                          (selectores ajustables).
  3) Boletín Oficial                   -> ver NOTA al final del archivo.

Uso:
    pip install -r requirements.txt
    python actualizar_noticias.py

Resultado:
    noticias.json  (en la misma carpeta)
"""

import json
import re
import sys
import html
import datetime
from urllib.parse import urljoin

import requests
import feedparser
from bs4 import BeautifulSoup
from dateutil import parser as dateparser

# ------------------------------------------------------------------
# CONFIGURACIÓN
# ------------------------------------------------------------------
SALIDA = "noticias.json"          # archivo que lee la web
SALIDA_RSS = "feed.xml"           # canal RSS (lectores de noticias y boletín automático)
SITIO = "https://enmodoseguro.github.io/En-modo-Seguro/"
MAX_RSS = 30
MAX_NOTICIAS = 150                # tope de noticias guardadas
DIAS_ARCHIVO = 7                  # se muestran las noticias de los últimos N días
TIMEOUT = 20                      # segundos máximos por pedido
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "application/rss+xml, application/xml, text/xml, application/atom+xml, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
}

# --- 1) Portales del seguro con RSS -------------------------------
# En sitios WordPress el feed suele estar en <dominio>/feed/.
# Agregá o quitá fuentes libremente.
FEEDS_RSS = [
    {"nombre": "Mercado y Seguros",   "url": "https://mercadosyseguros.com/feed/"},
    {"nombre": "100% Seguro",         "url": "https://100seguro.com.ar/feed/"},
    {"nombre": "El Seguro en Acción", "url": "https://elseguroenaccion.com.ar/feed/"},
    {"nombre": "Informe Operadores",  "url": "https://www.informeoperadores.com.ar/feed/"},
    {"nombre": "NBS",                 "url": "https://nbs.ar/feed/"},
    {"nombre": "Prensa Aseguradora",  "url": "https://www.prensaaseguradora.com/blog-feed.xml"},
    # Todo Riesgo: su /feed/ daba 404; se prueba la dirección alternativa de WordPress
    {"nombre": "Todo Riesgo",         "url": "https://todoriesgo.com.ar/?feed=rss2"},
    # --- Estas NO exponen un RSS estándar (su /feed/ da 404). Quedan
    #     comentadas para no ensuciar el registro; si encontramos su feed
    #     real, se descomentan y vuelven a sumar.
    # {"nombre": "Tiempo de Seguros",   "url": "https://www.tiempodeseguros.com.ar/feed/"},
    # {"nombre": "Onda Seguro",         "url": "https://www.ondaseguro.com.ar/feed/"},
]

# --- 2) Páginas de organismos para scrapear -----------------------
# "best-effort": si el sitio cambia su HTML, ajustá los selectores CSS.
# Dejalo vacío [] para usar solo RSS, o descomentá los ejemplos y
# ajustá la URL del listado de noticias y los selectores.
PAGINAS_HTML = [
    # {
    #     "nombre": "SSN",
    #     "url": "https://www.argentina.gob.ar/superintendencia-de-seguros/noticias",
    #     "item": "article a, .listado-noticias li a",   # cada noticia
    #     "titulo_attr": "text",                          # 'text' o un atributo
    # },
    # {
    #     "nombre": "SRT",
    #     "url": "https://www.argentina.gob.ar/srt/prensa",
    #     "item": "article a, .views-row a",
    #     "titulo_attr": "text",
    # },
]

# --- Clasificación por palabras clave -----------------------------
CATEGORIAS = [
    ("Regulación", ["ssn", "srt", "resol", "superintendencia", "normativa",
                    "reglament", "boletín oficial", "riesgos del trabajo"]),
    ("Innovación", ["insurtech", "tecnolog", "digital", "innova",
                    "datos abiertos", "inteligencia artificial", "siep"]),
    ("Mercado",    ["compañ", "aseguradora", " art ", "ceo", "fusión",
                    "ranking", "primaje", "productor", "nombramiento"]),
]


# --- Filtro por tema: solo notas del mundo del seguro --------------
# Si una nota no menciona ninguno de estos términos, no se publica.
TEMA_SEGURO = re.compile(
    r"\bseguros?\b|asegurad|aseguramiento|reasegur|insurtech|insurance"
    r"|\bart\b|\barts\b|\bssn\b|\bsrt\b|\buart\b|\badeaa\b|\baacs\b|\bavira\b"
    r"|\bfapasa\b|\baapas\b|\bcesvi\b|\bsiep\b|superintendencia"
    r"|p[oó]liza|siniestr|cobertura|cauci[oó]n|solvencia|litigiosidad|granizo"
    r"|\bbrokers?\b|\bpas\b|productor(es)? asesor|\bprimas?\b|fraude|\briesgos?\b"
    r"|accidentes? (laboral|de trabajo)|enfermedad(es)? profesional|automotor"
    r"|\ballianz\b|\bmapfre\b|\bzurich\b|\bsancor\b|san crist[oó]bal|\bcoface\b"
    r"|\bmarsh\b|\baon\b|\bthb\b"
    r"|ciber|cyber",                       # ciberseguridad y ciberseguros
    re.I)

# Textos de relleno que algunos portales agregan al resumen
RELLENO = [
    re.compile(r"^Contenido publicado en el sitio \S+\s*", re.I),
    re.compile(r"La entrada .*? se public[oó] primero en .*$", re.I | re.S),
]

# --- "Lo más importante hoy" y "Cambios y normas" ------------------
MAX_DESTACADAS = 3                # tarjetas de "Lo más importante hoy"
DIAS_DESTACADAS = 4               # solo notas de los últimos N días
MAX_NORMAS = 8                    # novedades a guardar de CADA organismo
MAX_DOCUMENTOS = 3               # de esas, cuántas pueden ser resoluciones o informes con expediente
ORGANISMOS = [
    ("srt", re.compile(r"\bSRT\b|superintendencia de riesgos del trabajo", re.I)),
    ("ssn", re.compile(r"\bSSN\b|superintendencia de seguros", re.I)),
]
# Títulos en formato de expediente (RESOL-2026-…, IF-2026-…): no se destacan
EXPEDIENTE = re.compile(r"^\s*(RESOL|IF|DI|CIRCULAR)\s*-", re.I)
ACCION_NORMATIVA = re.compile(
    r"resoluci[oó]n|normativa|reglament|r[eé]gimen|derog|aprueb|aprob|actualiz|modific"
    r"|habilit|elimin|simplific|pr[oó]rrog|prorrog|extiend|l[ií]mites|lineamientos"
    r"|proh[ií]b|revoc|inhib|mult[aó]|sancion|d[eé]ficit|cronograma|obligatori", re.I)

# Código de expediente al principio del título: "IF-2026-124300663-APN-GEYE#SSN – ..."
CODIGO_EXPEDIENTE = re.compile(
    r"^\s*(RESOL|IF|DI|CIRCULAR)\s*-\s*(20\d\d)\s*-\s*(\d+)\s*-\s*APN\s*-\s*([A-Z]+)#([A-Z]+)"
    r"(?:\s*-\s*APN\s*-\s*[A-Z]+#[A-Z]+)*\s*[–—-]?\s*", re.I)
SIGLAS = {"SSN", "SRT", "ART", "ARTS", "RGAA", "RI", "SINIAS", "SIEP", "GAFILAT", "LA/FT", "PAS", "PBI",
          "IGJ", "BCRA", "AFIP", "ARCA", "UIF", "AAPAS", "ADIRA", "AACS", "FAPASA", "CABA", "IA"}
MINUSCULAS = {"a", "al", "de", "del", "el", "en", "la", "las", "los", "o", "u", "y", "e", "con", "por",
              "para", "sin", "su", "sus", "un", "una", "que", "se", "lo"}


def _ordenar_mayusculas(texto: str) -> str:
    """'VEHÍCULOS EXPUESTOS A RIESGO' -> 'Vehículos Expuestos a Riesgo' (respeta siglas y S.A.)."""
    letras = [c for c in texto if c.isalpha()]
    if not letras or sum(c.isupper() for c in letras) / len(letras) < 0.7:
        return texto
    palabras = []
    for i, p in enumerate(texto.split(" ")):
        limpia = p.strip("()[],;:.")
        if limpia.upper() in SIGLAS or "." in limpia or "/" in limpia:
            palabras.append(p)
        elif any(c.isdigit() for c in limpia):           # 3ER -> 3er
            palabras.append(p.lower())
        elif i > 0 and p.lower() in MINUSCULAS:
            palabras.append(p.lower())
        else:
            palabras.append(p[:1].upper() + p[1:].lower() if p[:1].isalpha() else
                            p[:1] + p[1:2].upper() + p[2:].lower())
    return " ".join(palabras)


def limpiar_expediente(item: dict) -> dict:
    """Saca el código de expediente del título y marca la nota como documento de la SSN o la SRT.
    'RESOL-2026-555-APN-SSN#MEC – IMPEDIMENTO PUNTO 7 RGAA – FICSA S.A'
        -> 'Resolución 555/2026 – Impedimento Punto 7 RGAA – Ficsa S.A' (organismo: ssn)"""
    m = CODIGO_EXPEDIENTE.match(item.get("titulo", ""))
    if not m:
        return item
    tipo, anio, numero, area, ministerio = m.groups()
    codigo = f"{area}#{ministerio}".upper()
    org = "srt" if "SRT" in codigo else "ssn" if "SSN" in codigo else ""
    resto = item["titulo"][m.end():].strip(" –—-.")
    partes = [_ordenar_mayusculas(p.strip()) for p in re.split(r"\s+[–—]\s+|\s+-\s+", resto) if p.strip()]
    resto = " – ".join(partes)
    fin = re.search(r"(?<=[a-záéíóúñ0-9])\. (?=[A-ZÁÉÍÓÚ])", resto[40:])
    if tipo.upper() != "RESOL" and len(resto) > 110 and fin:   # descripciones largas: solo la primera oración
        resto = resto[:40 + fin.start()]
    if tipo.upper() == "RESOL":
        resto = f"Resolución {numero}/{anio}" + (f" – {resto}" if resto else "")
    elif not resto:
        return item
    return dict(item, titulo=resto, doc=org or "ssn")


# Eventos sociales: se publican, pero nunca como "lo más importante"
EVENTO_SOCIAL = re.compile(
    r"c[oó]ctel|brindis|brind(?:[oó]|aron|amos|a|an) por|\bpolo\b|triple corona|premio|premiac|galard|distinci[oó]n"
    r"|aniversario|agasaj|festej|homenaje|santa misa|torneo|sorteo"
    r"|\bcelebr(a|an|[oó]|aron|aci[oó]n)\b|cumple \d+|(cierre|fin) de a[ñn]o"
    r"|d[ií]a del (seguro|productor)", re.I)

# Entrevistas en video: se muestran siempre las últimas publicadas, de canales del sector
CANAL_DIGITAL = "https://informeoperadores.com.ar/canal-digital/"   # página con videos embebidos
CANALES_YOUTUBE = {                                                  # canales de YouTube (feed RSS)
    "El Seguro y la Prevención": "UCr5nDBSuvL4NMTDxBHKuiCg",
}
MAX_VIDEOS = 12
# Videos que no se muestran nunca (código de YouTube y, al lado, de quién es)
VIDEOS_EXCLUIDOS = {
    "M5MNb1ayNDo",   # Entrevista a Nadia Torres Caffarel (Informe Operadores)
}
REVISAR_CANAL_DIGITAL = 8   # cuántos de los primeros videos de esa página se revisan
# Transmisiones en vivo con título genérico ("Emisión en directo de ..."): no se sabe de qué tratan
TITULO_GENERICO = re.compile(r"^\s*(emisi[oó]n|transmisi[oó]n)?\s*(en )?(directo|vivo)\b|emisi[oó]n en (directo|vivo)", re.I)


def _video_youtube(vid: str) -> dict | None:
    """Título, canal y fecha de un video de YouTube. None si no existe o es un 'short'."""
    try:
        r = requests.get("https://www.youtube.com/oembed",
                         params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
                         headers=HEADERS, timeout=TIMEOUT)
        if r.status_code != 200:
            print(f"        video {vid}: oEmbed HTTP {r.status_code}")
            return None
        o = r.json()
    except Exception as ex:
        print(f"        video {vid}: {ex}")
        return None
    if (o.get("height") or 0) > (o.get("width") or 1):      # video vertical ('short')
        return None
    fecha = ""
    try:
        pag = requests.get(f"https://www.youtube.com/watch?v={vid}", headers=HEADERS,
                           timeout=TIMEOUT).text
        m = (re.search(r'itemprop="(?:datePublished|uploadDate)" content="([^"]+)"', pag)
             or re.search(r'"(?:publishDate|uploadDate)":"([^"]+)"', pag))
        if m:
            fecha = m.group(1)
    except Exception:
        pass
    return {"id": vid, "titulo": html.unescape(o.get("title", "")).strip(),
            "canal": o.get("author_name", "").strip(), "fecha": fecha}


def leer_entrevistas(anteriores: list) -> list:
    """Las últimas entrevistas publicadas, de la más nueva a la más vieja.
    Los videos ya conocidos se reutilizan; si una fuente falla, se conservan los anteriores."""
    conocidos = {v["id"]: v for v in anteriores if isinstance(v, dict) and v.get("id")}
    hoy = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).isoformat(timespec="minutes")
    nuevos = {}

    # 1) Canales de YouTube, por su feed (trae título y fecha)
    for nombre, canal_id in CANALES_YOUTUBE.items():
        try:
            feed = feedparser.parse(_bajar(f"https://www.youtube.com/feeds/videos.xml?channel_id={canal_id}"))
        except Exception as ex:
            print(f"[ERROR] {nombre}: {ex}", file=sys.stderr)
            continue
        n = 0
        for e in feed.entries:
            vid = e.get("yt_videoid", "")
            if not re.fullmatch(r"[\w-]{11}", vid) or "/shorts/" in e.get("link", ""):
                continue
            nuevos[vid] = {"id": vid, "titulo": e.get("title", "").strip(),
                           "canal": e.get("author", nombre).strip() or nombre,
                           "fecha": e.get("published", "")}
            n += 1
        print(f"[OK]    {nombre}: {n} videos")

    # 2) Canal Digital de Informe Operadores (solo códigos: el resto se consulta a YouTube)
    try:
        pagina = _bajar(CANAL_DIGITAL).decode("utf-8", "ignore")
        ids = re.findall(r"youtube(?:-nocookie)?\.com/embed/([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", pagina)
        ids = list(dict.fromkeys(ids))[:REVISAR_CANAL_DIGITAL]
        primera_vez = not conocidos
        for vid in ids:
            if vid in nuevos:
                continue
            if vid in conocidos:
                nuevos[vid] = conocidos[vid]
                continue
            v = _video_youtube(vid)
            if v:
                # Sin fecha en YouTube: se toma el día en que apareció por primera vez
                if not v["fecha"] and not primera_vez:
                    v["fecha"] = hoy
                nuevos[vid] = v
        print(f"[OK]    Canal Digital: {len(ids)} videos revisados")
    except Exception as ex:
        print(f"[ERROR] Canal Digital: {ex}", file=sys.stderr)

    # Los que ya estaban y hoy no se pudieron consultar, se conservan
    for vid, v in conocidos.items():
        nuevos.setdefault(vid, v)

    def momento(v):
        try:
            d = dateparser.parse(v["fecha"])
            if d.tzinfo is None:
                d = d.replace(tzinfo=datetime.timezone.utc)
            return d.timestamp()
        except Exception:
            return 0
    lista = [v for v in nuevos.values() if v.get("titulo") and not TITULO_GENERICO.search(v["titulo"])
             and v.get("id") not in VIDEOS_EXCLUIDOS]
    lista.sort(key=momento, reverse=True)
    lista = lista[:MAX_VIDEOS]
    if lista:
        print(f"        Última entrevista: {lista[0]['titulo']} ({lista[0]['canal']}, {lista[0]['fecha'][:10]})")
    return lista or [v for v in anteriores if v.get("id") not in VIDEOS_EXCLUIDOS]


# Medios que publican solo sobre seguros: sus notas no pasan por el filtro de tema
# (por ejemplo "RUS. Impacto en Movimiento" no nombra la palabra seguro, pero es del sector)
FUENTES_DEL_SECTOR = {"Prensa Aseguradora", "Todo Riesgo"}

# Fecha al principio del resumen ("29 de diciembre de 2026. ...")
FECHA_INICIAL = re.compile(r"^\s*\d{1,2}\s+de\s+[a-záéíóú]+\s+(?:de\s+)?20\d\d\s*[.,:-]?\s*", re.I)


def limpiar_resumen(item: dict) -> dict:
    """Saca la fecha repetida al principio del resumen y descarta resúmenes que son
    solo una categoría ('Fallos', 'Estadisticas')."""
    resumen = FECHA_INICIAL.sub("", item.get("resumen") or "").strip()
    if len(resumen.split()) < 4:
        resumen = ""
    return dict(item, resumen=resumen)


def es_del_seguro(item: dict) -> bool:
    """True si la nota habla de seguros y tiene un título de verdad (no '824')."""
    if item.get("doc"):                     # documento de la SSN o la SRT
        return True
    titulo = item["titulo"]
    if len(re.sub(r"[^A-Za-zÁÉÍÓÚÑáéíóúñ]", "", titulo)) < 8:
        return False
    if item.get("fuente") in FUENTES_DEL_SECTOR:
        return True
    return bool(TEMA_SEGURO.search(titulo + " " + item["resumen"]))


def organismo_de(item: dict) -> str:
    """Devuelve 'ssn', 'srt' o '' según de quién habla el título."""
    if EXPEDIENTE.search(item["titulo"]):
        return ""
    for org, patron in ORGANISMOS:
        if patron.search(item["titulo"]):
            return org
    return ""


def puntaje(item: dict) -> int:
    """Qué tan importante es una nota para la agenda del sector."""
    if EXPEDIENTE.search(item["titulo"]):
        return 0
    p = 0
    if organismo_de(item):
        p += 4
    elif any(patron.search(item["resumen"]) for _, patron in ORGANISMOS):
        p += 2
    if ACCION_NORMATIVA.search(item["titulo"]):
        p += 3
    if TEMA_SEGURO.search(item["titulo"]):
        p += 1
    if item["resumen"]:
        p += 1
    return p


# Raíces tan comunes en el rubro que no sirven para comparar dos notas
COMUNES = {"segur", "asegu", "super", "nacio", "resol", "argen", "merca", "organ",
           "nueva", "nuevo", "sobre", "entre", "riesg", "traba", "siste", "compa"}


def _raices(texto: str) -> set:
    palabras = re.findall(r"[a-záéíóúñ0-9]+", texto.lower())
    return {w[:5] for w in palabras if len(w) > 4} - COMUNES


def _numeros_norma(texto: str) -> set:
    """Números de norma citados: "542/2026", "Resolución 542" y "RESOL-2026-542-…" cuentan igual."""
    nums = set(re.findall(r"(?<![\d/])(\d{1,5})/20\d\d\b", texto))  # no toma fechas como 14/11/2026
    nums |= set(re.findall(r"RESOL-20\d\d-(\d{1,5})\b", texto, re.I))
    nums |= set(re.findall(r"(?:resoluci[oó]n|circular|disposici[oó]n)(?:\s+(?:n[°º.ro]*|SSN|SRT))*\s+(\d{1,5})\b", texto, re.I))
    return nums


def misma_noticia(a: dict, b: dict) -> bool:
    """Más estricta que parecidas(): solo junta notas que cuentan casi lo mismo
    (por ejemplo, un portal que republica su propia nota con otro título)."""
    try:
        dias = abs((datetime.date.fromisoformat(a["fecha"])
                    - datetime.date.fromisoformat(b["fecha"])).days)
    except (KeyError, ValueError):
        return False
    if dias > 7:          # la página guarda una semana de noticias
        return False
    txt_a = a["titulo"] + " " + a.get("resumen", "")
    txt_b = b["titulo"] + " " + b.get("resumen", "")
    num_a, num_b = _numeros_norma(txt_a), _numeros_norma(txt_b)
    if num_a and num_b:
        return bool(num_a & num_b)
    x, y = _raices(txt_a), _raices(txt_b)
    comunes = len(x & y)
    en_titulo = len(_raices(a["titulo"]) & _raices(b["titulo"]))
    return ((comunes >= 8 and comunes / min(len(x), len(y)) >= 0.55)
            or (comunes >= 6 and en_titulo >= 3))


def parecidas(a: dict, b: dict) -> bool:
    """True si dos notas cuentan la misma noticia (publicada por dos medios).
    Ante la duda devuelve False: es preferible repetir una norma que perderla."""
    try:
        dias = abs((datetime.date.fromisoformat(a["fecha"])
                    - datetime.date.fromisoformat(b["fecha"])).days)
    except (KeyError, ValueError):
        dias = 99
    if dias > 7:
        return False
    txt_a = a["titulo"] + " " + a.get("resumen", "")
    txt_b = b["titulo"] + " " + b.get("resumen", "")
    # Si ambas citan número de norma, manda el número
    num_a = _numeros_norma(txt_a)
    num_b = _numeros_norma(txt_b)
    if num_a and num_b:
        return bool(num_a & num_b)

    def similitud(x, y):
        comunes = len(x & y)
        return comunes / min(len(x), len(y)) if comunes >= 3 else 0
    return (similitud(_raices(a["titulo"]), _raices(b["titulo"])) >= 0.6
            or similitud(_raices(txt_a), _raices(txt_b)) >= 0.4)


def elegir_destacadas(noticias: list) -> list:
    fechas = [n["fecha"] for n in noticias if n["fecha"]]
    if not fechas:
        return []
    desde = (datetime.date.fromisoformat(max(fechas))
             - datetime.timedelta(days=DIAS_DESTACADAS - 1)).isoformat()
    candidatas = [n for n in noticias if n["fecha"] >= desde and n["resumen"]
                  and not EVENTO_SOCIAL.search(n["titulo"])]
    candidatas.sort(key=lambda n: (puntaje(n), n["fecha"]), reverse=True)
    # Como máximo una destacada por medio, para que se repartan las voces.
    # Solo si no alcanzan los medios distintos, se completa con otra del mismo medio.
    elegidas = []
    for repetir_medio in (False, True):
        for n in candidatas:
            if len(elegidas) == MAX_DESTACADAS:
                break
            if n in elegidas or any(parecidas(n, e) for e in elegidas):
                continue
            if not repetir_medio and any(e.get("fuente") == n.get("fuente") for e in elegidas):
                continue
            elegidas.append(n)
    # Se mantienen en orden de importancia
    elegidas.sort(key=lambda n: (puntaje(n), n["fecha"]), reverse=True)
    return elegidas


def juntar_normas(noticias: list, anteriores: list) -> list:
    """Suma las novedades de SSN y SRT a las que ya estaban guardadas."""
    salida = []
    anteriores = [limpiar_expediente(n) for n in anteriores]
    todas = [dict(n, organismo=n.get("doc") or organismo_de(n)) for n in noticias] + list(anteriores)
    todas.sort(key=lambda n: n.get("fecha") or "", reverse=True)
    for org in ("ssn", "srt"):
        propias, documentos = [], 0
        for n in todas:
            if n.get("organismo") != org or any(parecidas(n, x) for x in propias):
                continue
            # Que los informes y resoluciones no tapen las noticias del organismo
            if n.get("doc"):
                if documentos == MAX_DOCUMENTOS:
                    continue
                documentos += 1
            propias.append({k: n.get(k, "") for k in
                            ("titulo", "resumen", "fuente", "fecha", "url", "organismo", "doc")})
            if len(propias) == MAX_NORMAS:
                break
        salida += propias
    salida.sort(key=lambda n: n["fecha"], reverse=True)
    return salida


MAX_RESOLUCIONES = 8              # "Resoluciones clave, explicadas"
NUMERO_RESOLUCION = re.compile(
    r"(?:resoluci[oó]n(?:\s+general)?|res\.)\s*(?:n[°º.]*\s*|ssn\s*|srt\s*)*(\d{1,5})\s*/\s*(20\d\d)", re.I)


# Punto de partida (resoluciones explicadas en diciembre de 2026); se usa solo la primera vez
RESOLUCIONES_INICIALES = [
    {
        "organismo": "ssn",
        "numero": "541/2026",
        "explicacion": "Postergación de nuevas exigencias hasta julio de 2027 en TPP",
        "detalle": "La Superintendencia de Seguros de la Nación (SSN) aprobó una nueva actualización del marco regulatorio aplicable al seguro de vehículos destinados al transporte de…",
        "fuente": "Prensa Aseguradora",
        "fecha": "2026-12-25",
        "url": "https://www.prensaaseguradora.com/post/ssn-postergaci%C3%B3n-de-nuevas-exigencias-hasta-julio-de-2027-en-tpp"
    },
    {
        "organismo": "ssn",
        "numero": "542/2026",
        "explicacion": "La SSN cambia las reglas del seguro automotor y habilita nuevas formas de cobertura e indemnización",
        "detalle": "La Resolución 542/2026 introduce una reforma de fondo en el régimen contractual de Automotores y Motovehículos. Las aseguradoras podrán diseñar sus propias condiciones de Casco y Accidentes Personales, con mayor…",
        "fuente": "100% Seguro",
        "fecha": "2026-12-22",
        "url": "https://100seguro.com.ar/la-ssn-cambia-las-reglas-del-seguro-automotor-y-habilita-nuevas-formas-de-cobertura-e-indemnizacion/"
    },
    {
        "organismo": "ssn",
        "numero": "527/2026",
        "explicacion": "La SSN concedió la apelación de una aseguradora contra una inhibición general de bienes",
        "detalle": "La Superintendencia de Seguros de la Nación concedió el recurso de apelación presentado por Providencia Compañía Argentina de Seguros S.A. contra la inhibición general de bienes que pesa sobre…",
        "fuente": "100% Seguro",
        "fecha": "2026-12-15",
        "url": "https://100seguro.com.ar/la-ssn-concedio-la-apelacion-de-una-aseguradora-contra-una-inhibicion-general-de-bienes/"
    },
    {
        "organismo": "ssn",
        "numero": "526/2026",
        "explicacion": "La SSN rechazó el plan de saneamiento de caucionera y le dio 30 días para adecuar sus riesgos retenidos",
        "detalle": "La Superintendencia de Seguros de la Nación (SSN) rechazó el Plan de Regularización y Saneamiento presentado por Aseguradores de Cauciones, luego de considerar que las medidas propuestas no…",
        "fuente": "100% Seguro",
        "fecha": "2026-12-15",
        "url": "https://100seguro.com.ar/la-ssn-rechazo-el-plan-de-saneamiento-de-caucionera-y-le-dio-30-dias-para-adecuar-sus-riesgos-retenidos/"
    },
    {
        "organismo": "ssn",
        "numero": "522/2026",
        "explicacion": "La SSN prohibió a Libra Seguros celebrar nuevos contratos por un déficit de cobertura de casi $9.523 millones",
        "detalle": "Mediante la Resolución 522/2026, el organismo de control intensificó las medidas cautelares sobre la aseguradora, que ya tenía una inhibición general de bienes, y le dio 15 días corridos para presentar un Plan de…",
        "fuente": "El Seguro en Acción",
        "fecha": "2026-12-13",
        "url": "https://elseguroenaccion.com.ar/la-ssn-prohibio-a-libra-seguros-celebrar-nuevos-contratos-por-un-deficit-de-cobertura-de-casi-9-523-millones/"
    },
    {
        "organismo": "ssn",
        "numero": "514/2026",
        "explicacion": "La SSN levantó la inhibición de bienes a una aseguradora tras regularizar su situación patrimonial",
        "detalle": "La Superintendencia de Seguros de la Nación (SSN) resolvió levantar la inhibición general de bienes que pesaba sobre Compagnie Française d’Assurance pour le Commerce Extérieur (Coface Sucursal…",
        "fuente": "100% Seguro",
        "fecha": "2026-12-09",
        "url": "https://100seguro.com.ar/la-ssn-levanto-la-inhibicion-de-bienes-a-una-aseguradora-tras-regularizar-su-situacion-patrimonial/"
    }
]


def juntar_resoluciones(noticias: list, normas: list, anteriores: list) -> list:
    """Resoluciones de la SSN y la SRT que algún medio explicó (nota con resumen).
    Se suman a las ya guardadas: de cada resolución queda la explicación más reciente."""
    por_numero = {}
    for r in anteriores:
        if isinstance(r, dict) and r.get("numero") and r.get("organismo"):
            por_numero[(r["organismo"], r["numero"])] = r
    for n in list(noticias) + list(normas):
        if n.get("doc") or not n.get("resumen"):
            continue
        org = n.get("organismo") or organismo_de(n)
        if org not in ("ssn", "srt"):
            continue
        m = NUMERO_RESOLUCION.search(n["titulo"] + " " + n["resumen"])
        if not m:
            continue
        clave = (org, f"{int(m.group(1))}/{m.group(2)}")
        previa = por_numero.get(clave)
        if previa and (previa.get("fecha") or "") >= (n.get("fecha") or ""):
            continue
        resumen = re.sub(r"^\s*RESOLUCI[OÓ]N\s+(?:SSN|SRT)?\s*N?[°º]?\s*\d{1,5}/20\d\d\s*[.\-–:]*\s*", "", n["resumen"], flags=re.I)
        if len(resumen) > 220:
            resumen = resumen[:217].rsplit(" ", 1)[0] + "…"
        por_numero[clave] = {"organismo": org, "numero": clave[1],
                             "explicacion": re.sub(r"^(SSN|SRT)\.\s*", "", n["titulo"]),
                             "detalle": resumen, "fuente": n.get("fuente", ""),
                             "fecha": n.get("fecha", ""), "url": n.get("url", "")}
    lista = sorted(por_numero.values(), key=lambda r: (r.get("fecha") or "", r["numero"]), reverse=True)
    return lista[:MAX_RESOLUCIONES]


def escribir_rss(noticias: list, destacadas: list, actualizado: datetime.datetime) -> None:
    """Canal RSS con las últimas noticias: primero las destacadas del día, después el resto."""
    from email.utils import format_datetime
    from xml.sax.saxutils import escape
    ar = datetime.timezone(datetime.timedelta(hours=-3))
    vistos, items = set(), []
    for n in list(destacadas) + list(noticias):
        clave = n.get("url") or n.get("titulo")
        if not n.get("titulo") or clave in vistos:
            continue
        vistos.add(clave)
        items.append(n)
    items = items[:MAX_RSS]
    partes = []
    for n in items:
        try:
            fecha = datetime.datetime.combine(datetime.date.fromisoformat(n["fecha"]),
                                              datetime.time(6, 0), tzinfo=ar)
        except (KeyError, ValueError):
            fecha = actualizado
        link = n.get("url") or SITIO
        texto = (n.get("resumen") or "").strip()
        fuente = n.get("fuente") or ""
        descripcion = (texto + " " if texto else "") + (f"Fuente: {fuente}." if fuente else "")
        partes.append(
            "    <item>\n"
            f"      <title>{escape(n['titulo'])}</title>\n"
            f"      <link>{escape(link)}</link>\n"
            f"      <guid isPermaLink=\"false\">{escape(clave_rss(n))}</guid>\n"
            f"      <pubDate>{format_datetime(fecha)}</pubDate>\n"
            f"      <category>{escape(n.get('categoria') or 'Mercado')}</category>\n"
            + (f"      <source url=\"{escape(SITIO)}\">{escape(fuente)}</source>\n" if fuente else "")
            + f"      <description>{escape(descripcion.strip())}</description>\n"
            "    </item>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>En modo seguro · Noticias del mercado asegurador</title>\n"
        f"    <link>{SITIO}</link>\n"
        f'    <atom:link href="{SITIO}feed.xml" rel="self" type="application/rss+xml"/>\n'
        "    <description>Las noticias del mercado asegurador argentino, reunidas y ordenadas cada día: "
        "novedades de la SSN y la SRT, entrevistas y datos del mercado.</description>\n"
        "    <language>es-AR</language>\n"
        f"    <lastBuildDate>{format_datetime(actualizado)}</lastBuildDate>\n"
        "    <image>\n"
        f"      <url>{SITIO}icon-192.png</url>\n"
        "      <title>En modo seguro · Noticias del mercado asegurador</title>\n"
        f"      <link>{SITIO}</link>\n"
        "    </image>\n"
        + "\n".join(partes) + "\n"
        "  </channel>\n"
        "</rss>\n")
    with open(SALIDA_RSS, "w", encoding="utf-8") as fp:
        fp.write(xml)


def clave_rss(n: dict) -> str:
    """Identificador estable de cada nota (no cambia aunque el robot corra varias veces)."""
    import hashlib
    base = n.get("url") or (n.get("fuente", "") + "|" + n.get("titulo", ""))
    return "enmodoseguro-" + hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def leer_anterior() -> dict:
    try:
        with open(SALIDA, encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return {}


def categorizar(texto: str) -> str:
    t = (texto or "").lower()
    for categoria, claves in CATEGORIAS:
        if any(k in t for k in claves):
            return categoria
    return "Mercado"


def limpiar(texto: str, n: int = 220) -> str:
    """Quita HTML, normaliza espacios y recorta."""
    if not texto:
        return ""
    txt = BeautifulSoup(texto, "html.parser").get_text(" ")
    txt = re.sub(r"\s+", " ", html.unescape(txt)).strip()
    for patron in RELLENO:
        txt = patron.sub("", txt).strip()
    if len(txt) > n:
        txt = txt[:n].rsplit(" ", 1)[0] + "…"
    return txt


def a_iso(valor: str) -> str:
    """Convierte cualquier fecha a 'AAAA-MM-DD' (o '' si no se puede)."""
    if not valor:
        return ""
    try:
        return dateparser.parse(valor).date().isoformat()
    except Exception:
        return ""


def extraer_imagen(entry) -> str:
    """Busca la imagen (miniatura) de una noticia dentro del feed."""
    # 1) media:thumbnail
    thumbs = entry.get("media_thumbnail") or []
    if thumbs and thumbs[0].get("url"):
        return thumbs[0]["url"]
    # 2) media:content
    for m in entry.get("media_content") or []:
        url = m.get("url", "")
        tipo = (str(m.get("type", "")) + str(m.get("medium", ""))).lower()
        if url and ("image" in tipo or url.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp"))):
            return url
    # 3) enclosures (archivos adjuntos)
    for enc in entry.get("enclosures") or []:
        if "image" in str(enc.get("type", "")).lower() and enc.get("href"):
            return enc["href"]
    # 4) primera imagen dentro del contenido o el resumen
    blob = ""
    if entry.get("content"):
        blob = entry["content"][0].get("value", "")
    blob = blob or entry.get("summary", "") or entry.get("description", "")
    if blob:
        img = BeautifulSoup(blob, "html.parser").find("img")
        if img and img.get("src"):
            return img["src"]
    return ""


def _bajar(url: str) -> bytes:
    """Descarga una URL con reintentos y headers de navegador. Devuelve bytes o lanza excepción."""
    ultimo = "sin respuesta"
    for intento in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=True)
            print(f"        GET {url} -> HTTP {r.status_code} ({len(r.content)} bytes)")
            if r.status_code == 200 and r.content:
                return r.content
            ultimo = f"HTTP {r.status_code}"
        except Exception as ex:
            ultimo = str(ex)
            print(f"        intento {intento + 1} de {url} falló: {ex}")
    raise RuntimeError(ultimo)


def _variantes(url: str) -> list:
    """Devuelve la URL dada y algunas variantes típicas de feed, por si /feed/ no es la correcta."""
    base = url.rstrip("/")
    raiz = base[:-5] if base.endswith("/feed") else base
    candidatas = [url, raiz + "/feed/", raiz + "/?feed=rss2", raiz + "/feed/rss/", raiz + "/rss"]
    out = []
    for v in candidatas:
        if v not in out:
            out.append(v)
    return out


def desde_rss(fuente: dict) -> list:
    """Lee un feed RSS (probando variantes) y devuelve una lista de noticias normalizadas."""
    d = None
    for u in _variantes(fuente["url"]):
        try:
            contenido = _bajar(u)
        except Exception as ex:
            print(f"        {u}: {ex}")
            continue
        parsed = feedparser.parse(contenido)
        if parsed.entries:
            d = parsed
            break
    if d is None:
        # Último recurso: que feedparser lo intente por su cuenta.
        d = feedparser.parse(fuente["url"], request_headers=HEADERS)

    items = []
    for e in d.entries:
        titulo = (e.get("title") or "").strip()
        if not titulo:
            continue
        resumen = limpiar(e.get("summary") or e.get("description") or "")
        fecha = a_iso(e.get("published") or e.get("updated") or "")
        items.append({
            "titulo": titulo,
            "resumen": resumen,
            "fuente": fuente["nombre"],
            "categoria": categorizar(titulo + " " + resumen),
            "fecha": fecha,
            "url": e.get("link") or "",
            "imagen": extraer_imagen(e),
        })
    return items


def desde_html(pagina: dict) -> list:
    """Scrapea un listado de noticias de una página (best-effort)."""
    items = []
    r = requests.get(pagina["url"], headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for el in soup.select(pagina["item"])[:15]:
        titulo = el.get_text(" ").strip()
        if not titulo or len(titulo) < 10:
            continue
        href = el.get("href", "")
        link = urljoin(pagina["url"], href) if href else ""
        items.append({
            "titulo": titulo,
            "resumen": "",
            "fuente": pagina["nombre"],
            "categoria": categorizar(titulo + " " + pagina["nombre"]),
            "fecha": "",
            "url": link,
            "imagen": "",
        })
    return items


def main():
    todas = []

    # 1) RSS (la base confiable)
    for fuente in FEEDS_RSS:
        try:
            nuevas = desde_rss(fuente)
            todas += nuevas
            print(f"[OK]    {fuente['nombre']}: {len(nuevas)} noticias")
        except Exception as ex:
            print(f"[ERROR] {fuente['nombre']}: {ex}", file=sys.stderr)

    # 2) Scraping de organismos (best-effort)
    for pagina in PAGINAS_HTML:
        try:
            nuevas = desde_html(pagina)
            todas += nuevas
            print(f"[OK]    {pagina['nombre']}: {len(nuevas)} noticias")
        except Exception as ex:
            print(f"[ERROR] {pagina['nombre']}: {ex}", file=sys.stderr)

    # Documentos de la SSN/SRT con código de expediente: título legible
    todas = [limpiar_resumen(limpiar_expediente(it)) for it in todas]

    # Quitar duplicados por título
    vistas, unicas = set(), []
    for it in todas:
        clave = it["titulo"].lower()
        if clave in vistas:
            continue
        vistas.add(clave)
        unicas.append(it)

    # Dejar solo las notas de seguros
    total = len(unicas)
    unicas = [it for it in unicas if es_del_seguro(it)]
    print(f"Filtro por tema: quedan {len(unicas)} de {total} notas")

    # Si no se pudo leer ninguna fuente, no pisar lo que ya está publicado
    if not unicas:
        print("Sin resultados: se conserva el archivo anterior. Revisá conexión o las URLs.")
        return

    # Ordenar por fecha y, dentro del mismo día, por importancia
    unicas.sort(key=lambda x: (x["fecha"] or "0000-00-00", puntaje(x)), reverse=True)

    # La misma noticia publicada dos veces con otro título: queda la más reciente
    sin_repetir = []
    for it in unicas:
        if not any(misma_noticia(it, x) for x in sin_repetir):
            sin_repetir.append(it)
    if len(sin_repetir) < len(unicas):
        print(f"Repetidas con otro título: se quitaron {len(unicas) - len(sin_repetir)}")
    unicas = sin_repetir
    # "Lo más importante" se elige solo entre lo que publican hoy los portales
    destacadas = elegir_destacadas(unicas)
    anterior = leer_anterior()

    # Se suman las noticias de los días anteriores que ya estaban guardadas
    hoy_ar = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).date()
    desde_archivo = (hoy_ar - datetime.timedelta(days=DIAS_ARCHIVO - 1)).isoformat()
    titulos = {it["titulo"].lower() for it in unicas}
    urls = {it.get("url") for it in unicas if it.get("url")}
    guardadas = 0
    for it in anterior.get("noticias", []):
        if not isinstance(it, dict) or not it.get("titulo"):
            continue
        it = limpiar_resumen(limpiar_expediente(dict({"resumen": "", "fuente": "", "categoria": "", "url": "", "imagen": "", "fecha": ""}, **it)))
        if (it.get("fecha") or "") < desde_archivo or it["fecha"] > hoy_ar.isoformat():
            continue
        if it["titulo"].lower() in titulos or (it.get("url") and it["url"] in urls):
            continue
        if not es_del_seguro(it) or any(misma_noticia(it, x) for x in unicas):
            continue
        unicas.append(it)
        titulos.add(it["titulo"].lower())
        guardadas += 1
    unicas.sort(key=lambda x: (x["fecha"] or "0000-00-00", puntaje(x)), reverse=True)
    unicas = [it for it in unicas if (it["fecha"] or "") >= desde_archivo or not it["fecha"]]
    print(f"Días anteriores: se suman {guardadas} noticias ya guardadas (desde el {desde_archivo})")
    normas = juntar_normas(unicas, anterior.get("normas", []))
    resoluciones = juntar_resoluciones(unicas, normas,
                                       anterior.get("resoluciones", RESOLUCIONES_INICIALES))
    entrevistas = leer_entrevistas(anterior.get("entrevistas", []))
    # Los documentos con expediente van solo a "Cambios y normas"
    unicas = [it for it in unicas if not it.get("doc")]
    unicas = unicas[:MAX_NOTICIAS]

    # Hora de Argentina (UTC-3), aunque el robot corra en un servidor de otra zona
    ar = datetime.timezone(datetime.timedelta(hours=-3))
    salida = {
        "actualizado": datetime.datetime.now(ar).isoformat(timespec="minutes"),
        "total": len(unicas),
        "destacadas": destacadas,
        "normas": normas,
        "resoluciones": resoluciones,
        "entrevistas": entrevistas,
        "noticias": unicas,
    }
    with open(SALIDA, "w", encoding="utf-8") as fp:
        json.dump(salida, fp, ensure_ascii=False, indent=2)
    try:
        escribir_rss(unicas, destacadas, datetime.datetime.now(ar))
        print(f"✓ Canal RSS guardado en '{SALIDA_RSS}'")
    except Exception as ex:                 # el canal RSS nunca debe frenar la actualización
        print(f"[ERROR] Canal RSS: {ex}", file=sys.stderr)

    print(f"\n✓ {len(unicas)} noticias, {len(destacadas)} destacadas y "
          f"{len(normas)} novedades de SSN/SRT y {len(entrevistas)} entrevistas guardadas en '{SALIDA}'")


if __name__ == "__main__":
    main()

# ==================================================================
# NOTA sobre el BOLETÍN OFICIAL y la SSN/SRT
# ------------------------------------------------------------------
# - Los feeds RSS de los portales del seguro ya traen, en la práctica,
#   gran parte de las resoluciones y noticias de la SSN y la SRT,
#   porque esos medios las cubren.
# - Scrapear directamente argentina.gob.ar (SSN/SRT) es posible pero
#   FRÁGIL: si cambian el HTML, hay que actualizar los selectores de
#   PAGINAS_HTML. Por eso vienen como ejemplo comentado.
# - El Boletín Oficial (boletinoficial.gob.ar) carga el contenido con
#   JavaScript y conviene usar su API/servicio de avisos, lo cual es un
#   paso más avanzado. Si querés, lo armamos aparte.
# ==================================================================
