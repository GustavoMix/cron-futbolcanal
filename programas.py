"""Distingue lo que se juega de lo que se emite: partido, programa o votación.

La IA ya separa muchos casos, pero no todos: una votación de goles ("Qué Golazo: Aurora vs Real
Oruro") trae dos equipos y no es un partido, y "¡ABB se queda en primera!" a las 22:30 es el
programa Deporteros. Aquí se decide con reglas sobre lo leído y el texto de la publicación, así
que también corrige lo que se leyó antes, sin volver a gastar la IA.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter


def simple(texto: str) -> str:
    """Minúsculas y sin acentos."""
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()


# Nombre con el que sale en la app, cómo se lo reconoce (sin acentos) y de qué trata.
# Para sumar un programa basta con añadir una fila.
PROGRAMAS = (
    ("Galácticos", re.compile(r"\b(?:los )?galacticos\b"), "Análisis y debate del fútbol boliviano"),
    ("Deporteros", re.compile(r"\b(?:los )?deporteros\b"), "Noticias y debate deportivo"),
)
QUE_GOLAZO = re.compile(r"\bque ?golazo\b")
VOTACION = re.compile(r"\bque ?golazo\b|\bvota(?:cion|ciones)\b|\bvota (?:asi|por|aqui)\b|\b(?:tu|su) voto\b")
ESPORTS = re.compile(r"liga del dragon|e-?football|e-?sports?\b|futbol virtual|gaming")
HORA = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
CERCA = 120                  # letras entre el nombre del programa y su hora ("GALÁCTICOS, este domingo a las 22:00")
VACIAS = {"programa", "especial", "partido", "partidos", "entel", "futbol", "homenaje"}


def nombre_de_programa(texto: str) -> str:
    """El programa conocido que nombra el texto, o vacío si no nombra ninguno (o nombra varios)."""
    t = simple(texto)
    hallados = [nombre for nombre, patron, _ in PROGRAMAS if patron.search(t)]
    return hallados[0] if len(hallados) == 1 else ""


def _programa_a_esa_hora(texto: str, hora: str) -> str:
    """El programa que el texto anuncia justo a esa hora: "#Deporteros ... a partir de las 22:30"."""
    t = simple(texto)
    for nombre, patron, _ in PROGRAMAS:
        for m in patron.finditer(t):
            h = HORA.search(t, m.end(), m.end() + CERCA)
            if h and f"{int(h.group(1)):02d}:{h.group(2)}" == hora:
                return nombre
    return ""


def _tema(titulo: str, programa: str) -> str:
    """"Galácticos: Bolívar vs Always Ready" -> "Bolívar vs Always Ready"."""
    # Letra por letra para que las posiciones sin acentos sean las mismas que en el original.
    base = "".join(simple(c)[:1] or " " for c in titulo)
    for nombre, patron, _ in PROGRAMAS:
        m = patron.search(base) if nombre == programa else None
        if m:
            titulo = f"{titulo[:m.start()]} {titulo[m.end():]}"
            break
    else:
        if simple(titulo).startswith(simple(programa)):
            titulo = titulo[len(programa):]
    return re.sub(r"\s+", " ", titulo).strip(" :-–|·,.")


def clasificar(e: dict, p: dict | None) -> dict | None:
    """El evento con su `tipo` correcto, o None si no anuncia nada que se pueda ver a una hora.

    `p` es la publicación de la que salió (None si ya no está en el historial).
    """
    if e.get("programa"):        # ya clasificado (viene de una corrida anterior)
        return e
    texto = (p or {}).get("texto") or ""
    titulo, equipos = e.get("titulo") or "", bool(e.get("local") and e.get("visitante"))
    con_hora, final = bool(e.get("hora_confirmada", True)), e.get("estado") == "finalizado"
    dicho = simple(f"{titulo} {e.get('competencia') or ''} {texto}")
    pista = e.get("tipo_ia") or ""

    if ESPORTS.search(dicho):
        e = {**e, "categoria": "esports"}

    # 1) Votación del público: dos equipos "enfrentados", sin hora y sin resultado.
    if not final and not con_hora and (pista == "votacion" or VOTACION.search(dicho)):
        nombre = "Qué Golazo" if QUE_GOLAZO.search(dicho) else "Votación"
        return {**e, "tipo": "votacion", "programa": nombre, "titulo": nombre, "tema": "",
                "cruces": [titulo] if equipos else [], "local": "", "visitante": "", "canal": "", "senal": "",
                "descripcion": "El público vota en Facebook"}

    # 2) Programa: lo dice el título, el texto a esa misma hora, o la IA.
    hora = (e.get("fecha") or "")[11:16] if con_hora else ""
    programa = "" if equipos else nombre_de_programa(titulo)
    if not programa and hora and not final:
        programa = _programa_a_esa_hora(texto, hora)
    if not programa and pista == "programa" and not final:
        programa = e.get("programa_ia") or ""
    if programa:
        # Un video del mismo programa sin hora es un trozo de lo ya emitido, no un anuncio.
        if not con_hora and (p or {}).get("video"):
            return None
        descripcion = next((d for n, _, d in PROGRAMAS if n == programa), "")
        return {**e, "tipo": "programa", "programa": programa, "tema": _tema(titulo, programa),
                "local": "", "visitante": "", "descripcion": e.get("descripcion") or descripcion}

    if equipos:
        # Un resultado publicado antes de que empezara el partido es una mala lectura.
        if final and con_hora and e.get("publicado_unix", 0) < e["inicio_unix"]:
            e = {**e, "estado": "programado", "marcador_local": None, "marcador_visitante": None}
        return {**e, "tipo": "partido"}

    # 3) Ni equipos, ni hora, ni canal: declaraciones, clips... no hay nada que anunciar.
    if not con_hora and not e.get("canal") and not e.get("senal"):
        return None
    return {**e, "tipo": "programa"}


def _palabras(e: dict) -> set[str]:
    return {x for x in re.split(r"[^a-z0-9]+", simple(e.get("titulo") or "")) if len(x) > 4} - VACIAS


def _mismo(a: dict, b: dict) -> bool:
    """¿Los dos anuncios (que no son partidos) son de la misma emisión?"""
    if a["tipo"] != b["tipo"] or a["fecha"][:10] != b["fecha"][:10]:
        return False
    if a["hora_confirmada"] and b["hora_confirmada"] and a["inicio_unix"] != b["inicio_unix"]:
        return False
    if a.get("programa") or b.get("programa"):
        return a.get("programa") == b.get("programa")
    return len(_palabras(a) & _palabras(b)) >= 2


def _titular(e: dict):
    if e.get("programa") and e["tipo"] == "programa":
        e["titulo"] = f"{e['programa']}: {e['tema']}" if e.get("tema") else e["programa"]


def unir(eventos: list[dict]) -> list[dict]:
    """Cada emisión una sola vez, con lo que dicen todos sus anuncios, y lo habitual de cada programa.

    De varios anuncios gana el que dice la hora y, entre esos, el tema del más nuevo.
    """
    listos = [e for e in eventos if e.get("tipo") == "partido"]
    otros = sorted((dict(e) for e in eventos if e.get("tipo") != "partido"),
                   key=lambda e: (not e["hora_confirmada"], -e.get("publicado_unix", 0)))
    unicos: list[dict] = []
    for e in otros:
        previo = next((u for u in unicos if _mismo(u, e)), None)
        if previo is None:
            unicos.append(e)
            continue
        for campo in ("tema", "descripcion", "conductores", "competencia", "estadio", "categoria"):
            previo[campo] = previo.get(campo) or e.get(campo) or previo.get(campo)
        if not (previo.get("canal") or previo.get("senal")):
            previo["canal"], previo["senal"] = e.get("canal", ""), e.get("senal", "")
        if e.get("cruces"):
            previo["cruces"] = list(dict.fromkeys([*(previo.get("cruces") or []), *e["cruces"]]))

    # Lo habitual: canal y hora que más se repiten en los anuncios de ese programa.
    for nombre in {e["programa"] for e in unicos if e["tipo"] == "programa" and e.get("programa")}:
        suyos = [e for e in unicos if e.get("programa") == nombre]
        canales = Counter((e.get("canal", ""), e.get("senal", "")) for e in suyos if e.get("canal"))
        horas = Counter(e["fecha"][11:16] for e in suyos if e["hora_confirmada"])
        for e in suyos:
            if canales and not e.get("canal") and not e.get("senal"):
                e["canal"], e["senal"] = canales.most_common(1)[0][0]
            if horas and not e["hora_confirmada"] and horas.most_common(1)[0][1] >= 2:
                e["hora_habitual"] = horas.most_common(1)[0][0]   # orientativa: el anuncio no la dice
    for e in unicos:
        _titular(e)
        for campo in ("tema", "descripcion", "conductores"):
            if not e.get(campo):
                e.pop(campo, None)
    return sorted(listos + unicos, key=lambda e: e["inicio_unix"])


def limpiar_previos(previos: list[dict] | None, publicaciones: list[dict]) -> list[dict]:
    """Los eventos de la corrida anterior, clasificados con las reglas de hoy."""
    por_id, limpios = {p["id"]: p for p in publicaciones}, []
    for e in previos or []:
        try:
            nuevo = clasificar(e, por_id.get(e.get("publicacion")))
        except (KeyError, TypeError, AttributeError):
            continue             # un dato viejo con otro formato no debe romper la corrida
        if nuevo:
            limpios.append(nuevo)
    return limpios
