"""Prueba suelta para entender por qué Gemini rechaza algunas imágenes (corre desde GitHub Actions).

Manda unas pocas peticiones distintas y cuenta, para cada una, si salió bien y qué respondió Google.
No guarda nada y no imprime la clave.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request

import agenda_ia

RAW = "https://raw.githubusercontent.com/GustavoMix/cron-futbolcanal/datos/"
MALA = "media/entelgol/f_122142762968922481.jpg"     # falla siempre en el cron
BUENA = "media/entelgol/f_122142782306922481.jpg"    # se lee bien
ESQUEMA_MINIMO = {"type": "object", "properties": {"eventos": {"type": "array", "items": {"type": "object", "properties": {
    "titulo": {"type": "string"}}, "required": ["titulo"]}}}, "required": ["eventos"]}


def bajar(ruta: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(RAW + ruta, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
        return r.read()


def texto_de(feed: dict, archivo: str) -> str:
    for p in feed["publicaciones"]:
        if any(i["archivo"] == archivo for i in p.get("imagenes", [])):
            return (p.get("texto") or "")[:2000]
    return ""


def cuerpo(imagen: bytes | None, texto: str, esquema=agenda_ia.ESQUEMA, formato=True, libre=None) -> dict:
    instruccion = libre or agenda_ia.INSTRUCCIONES.format(
        origen="Esta imagen", anuncio="la imagen", publicado="2026-11-29 11:00, domingo", texto=texto)
    partes = [{"type": "text", "text": instruccion}]
    if imagen is not None:
        partes.append({"type": "image", "mime_type": "image/jpeg", "data": base64.standard_b64encode(imagen).decode()})
    c = {"model": agenda_ia.MODELO, "input": partes}
    if formato:
        c["response_format"] = {"type": "text", "mime_type": "application/json", "schema": esquema}
    return c


def probar(nombre: str, c: dict):
    inicio = time.time()
    try:
        r = agenda_ia.pedir_a_gemini(os.environ["GEMINI_API_KEY"].strip(), c)
        print(f"OK     {time.time() - inicio:5.1f}s  {nombre}  (campos: {sorted(r)[:4]})", flush=True)
    except urllib.error.HTTPError as e:
        try:
            error = json.loads(e.detalle).get("error", {})
            motivo = f"{error.get('status')}: {error.get('message')}"
        except ValueError:
            motivo = e.detalle[:150]
        print(f"FALLO  {time.time() - inicio:5.1f}s  {nombre}  -> HTTP {e.code} {motivo}", flush=True)
    except Exception as e:
        print(f"FALLO  {nombre}  -> {type(e).__name__}: {e}", flush=True)


def main():
    agenda_ia.REINTENTOS = 0          # aquí se quiere ver cada fallo tal cual
    feed = json.loads(bajar("feed.json"))
    mala, buena = bajar(MALA), bajar(BUENA)
    print(f"imágenes: mala {len(mala)} bytes, buena {len(buena)} bytes; modelo {agenda_ia.MODELO}", flush=True)
    t_mala, t_buena = texto_de(feed, MALA), texto_de(feed, BUENA)
    pruebas = [
        ("1. texto solo, simple (1/3)", cuerpo(None, "", formato=False, libre="Responde solo: ok")),
        ("1. texto solo, simple (2/3)", cuerpo(None, "", formato=False, libre="Responde solo: ok")),
        ("1. texto solo, simple (3/3)", cuerpo(None, "", formato=False, libre="Responde solo: ok")),
        ("2. imagen BUENA, pedido normal (1/3)", cuerpo(buena, t_buena)),
        ("2. imagen BUENA, pedido normal (2/3)", cuerpo(buena, t_buena)),
        ("2. imagen BUENA, pedido normal (3/3)", cuerpo(buena, t_buena)),
        ("3. imagen MALA, pedido normal (1/2)", cuerpo(mala, t_mala)),
        ("3. imagen MALA, pedido normal (2/2)", cuerpo(mala, t_mala)),
        ("4. imagen MALA, esquema mínimo", cuerpo(mala, t_mala, esquema=ESQUEMA_MINIMO)),
        ("5. imagen MALA, sin formato de respuesta", cuerpo(mala, t_mala, formato=False)),
        ("6. imagen MALA, sin el texto de la publicación", cuerpo(mala, "")),
        ("7. imagen MALA, pregunta simple", cuerpo(mala, "", formato=False, libre="Describe esta imagen en una frase.")),
        ("8. imagen BUENA, pregunta simple", cuerpo(buena, "", formato=False, libre="Describe esta imagen en una frase.")),
    ]
    for i, (nombre, c) in enumerate(pruebas):
        if i:
            time.sleep(7)
        probar(nombre, c)


IMAGENES = [("buena", BUENA), ("mala", MALA), ("mala", "media/futbolcanal/f_122188230338653203.jpg"),
            ("mala", "media/entelgol/f_122142744530922481.jpg"), ("buena", "media/entelgol/f_122142860606922481.jpg"),
            ("buena", "media/entelgol/f_122142857864922481.jpg")]


def preparar():
    import tempfile
    from pathlib import Path
    carpeta = Path(tempfile.mkdtemp())
    publicaciones = []
    for i, (clase, ruta) in enumerate(IMAGENES):
        destino = carpeta / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(bajar(ruta))
        publicaciones.append({"id": f"d{i}", "fuente": "x", "texto": f"Partidos de hoy: A vs B ({clase})", "tipo": "foto",
                              "fecha_unix": time.time() - 3600, "imagenes": [{"archivo": ruta, "texto_ocr": ""}]})
    return carpeta, publicaciones


def registrar_pedidos():
    """Anota cada pedido a Google con su hora y resultado."""
    original, inicio = agenda_ia.pedir_a_gemini, time.time()

    def con_registro(clave, cuerpo):
        n = len(json.dumps(cuerpo))
        try:
            r = original(clave, cuerpo)
            print(f"      [{time.time() - inicio:5.1f}s] pedido OK     ({n} bytes)", flush=True)
            return r
        except urllib.error.HTTPError as e:
            print(f"      [{time.time() - inicio:5.1f}s] pedido FALLÓ  HTTP {e.code} ({n} bytes)", flush=True)
            raise
    agenda_ia.pedir_a_gemini = con_registro
    return original


def resumen(imagenes, publicaciones):
    for (clase, ruta), p in zip(imagenes, publicaciones):
        img = p["imagenes"][0]
        print(f"    {clase:6} {ruta.split('/')[-1]}: {'LEÍDA' if 'ia_eventos' in img else 'sin leer'}", flush=True)


def variante(titulo: str, reintentos: int, modo: str):
    print(f"--- {titulo}", flush=True)
    carpeta, publicaciones = preparar()
    agenda_ia.REINTENTOS = reintentos
    original = registrar_pedidos()
    clave = os.environ["GEMINI_API_KEY"].strip()
    try:
        if modo == "leer_afiches":
            agenda_ia.leer_afiches(carpeta, publicaciones, {"ia": {"max_imagenes_por_corrida": 6}})
        else:   # "analizar": lo mismo que hace leer_afiches, sin su envoltura
            for i, p in enumerate(publicaciones):
                if i:
                    time.sleep(7)
                try:
                    p["imagenes"][0]["ia_eventos"], _, _ = agenda_ia.analizar(
                        lambda c: agenda_ia.pedir_a_gemini(clave, c), agenda_ia.MODELO, carpeta / p["imagenes"][0]["archivo"], p)
                except Exception as e:
                    print(f"      falló: {type(e).__name__} {e}", flush=True)
    finally:
        agenda_ia.pedir_a_gemini = original
    resumen(IMAGENES, publicaciones)


def como_el_cron():
    variante("A. analizar() una por una, sin reintentos, pausa de 7 s", 0, "analizar")
    variante("B. leer_afiches() sin reintentos", 0, "leer_afiches")
    variante("C. leer_afiches() con reintentos (como en el cron)", 2, "leer_afiches")


if __name__ == "__main__":
    main()
    como_el_cron()
