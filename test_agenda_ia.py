"""Pruebas sin llamar a la IA: se usan respuestas falsas."""
import io
import json
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path

import agenda_ia as ia


def bo(dia, hora=0, minuto=0):
    return datetime(2026, 11, dia, hora, minuto, tzinfo=ia.TZ_BO)


def evento(fecha="2026-11-29", hora="17:15", local="Bolívar", visitante="Always Ready", **extra):
    return {"fecha": fecha, "hora": hora, "local": local, "visitante": visitante,
            "titulo": "", "competencia": "Liga", "canal": "", **extra}


class Falso:
    def __init__(self, eventos=(), error=None, respuesta=None):
        self.pedidos, self.error = [], error
        self.respuesta = respuesta or {"status": "completed", "outputs": [
            {"type": "text", "text": json.dumps({"eventos": list(eventos)})}]}

    def __call__(self, cuerpo):
        self.pedidos.append(cuerpo)
        if self.error:
            raise self.error
        return self.respuesta


class Base(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.salida = Path(carpeta.name)
        (self.salida / "media").mkdir()
        (self.salida / "media" / "a.jpg").write_bytes(b"imagen")

    def pub(self, texto="Fixture de la fecha", dia=26, id="p1", imagenes=1, hora=1):
        return {"id": id, "fuente": "entelgol", "texto": texto, "fecha_unix": int(bo(dia, hora).timestamp()),
                "imagenes": [{"archivo": "media/a.jpg", "texto_ocr": ""} for _ in range(imagenes)]}

    def leer(self, falso, publicaciones):
        ia.leer_afiches(self.salida, publicaciones, {"ia": {"pausa_seg": 0}}, pedir=falso,
                        ahora=bo(27, 15).timestamp())


class Afiches(Base):
    def test_guarda_eventos_y_no_repite(self):
        p = self.pub()
        falso = Falso([evento()])
        self.leer(falso, [p])
        self.leer(falso, [p])
        self.assertEqual(len(falso.pedidos), 1)
        [e] = ia.eventos_del_feed([p])
        self.assertEqual(e["titulo"], "Bolívar vs Always Ready")
        self.assertEqual(e["inicio_unix"], int(bo(29, 17, 15).timestamp()))

    def test_salta_imagenes_viejas_o_sin_anuncio(self):
        falso = Falso()
        self.leer(falso, [self.pub(dia=1), self.pub(texto="Feliz día a todos")])
        self.assertEqual(falso.pedidos, [])

    def test_los_calendarios_van_primero(self):
        suelto = self.pub(texto="Partido hoy 19:00", dia=27, id="nuevo")
        calendario = self.pub(dia=25, id="calendario")
        cola = ia.pendientes([suelto, calendario], bo(27, 15).timestamp(), 7)
        self.assertEqual([p["id"] for p, _ in cola], ["calendario", "nuevo"])

    def test_si_falla_o_no_se_entiende_queda_pendiente(self):
        for falso in (Falso(error=ConnectionError("sin red")), Falso(respuesta={"status": "failed"})):
            p = self.pub()
            self.leer(falso, [p])
            self.assertNotIn("ia_eventos", p["imagenes"][0])

    def test_con_el_cupo_agotado_se_detiene(self):
        error = urllib.error.HTTPError("u", 429, "cupo", {}, io.BytesIO())
        falso = Falso(error=error)
        self.leer(falso, [self.pub(imagenes=5)])
        self.assertEqual(len(falso.pedidos), 1)

    def test_tras_tres_fallos_seguidos_se_detiene(self):
        falso = Falso(error=ConnectionError("sin red"))
        self.leer(falso, [self.pub(imagenes=5)])
        self.assertEqual(len(falso.pedidos), 3)

    def test_formatos_de_fecha_y_canal(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [{**evento(fecha="29/11/26"), "canal": "Canal 61"},
                                          evento(fecha="28/11", local="Aurora", visitante="Blooming")]
        eventos = ia.eventos_del_feed([p])
        self.assertEqual([e["fecha"][:10] for e in eventos], ["2026-11-28", "2026-11-29"])
        self.assertEqual(eventos[1]["canal"], "61")

    def test_guarda_la_senal_y_no_confunde_espn2_con_el_canal_2(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [
            {**evento(), "senal": "ESPN2", "canal": "61"},
            {**evento(local="Chelsea", visitante="Crystal Palace"), "senal": "ESPN2", "canal": "ESPN2"},
        ]
        por_titulo = {e["titulo"]: e for e in ia.eventos_del_feed([p])}
        self.assertEqual((por_titulo["Bolívar vs Always Ready"]["senal"], por_titulo["Bolívar vs Always Ready"]["canal"]),
                         ("ESPN2", "61"))
        # "ESPN2" no es el canal 2; el número sale de la leyenda: otro evento ya dice que ESPN2 es el 61.
        self.assertEqual(por_titulo["Chelsea vs Crystal Palace"]["canal"], "61")

    def test_la_leyenda_completa_la_senal_o_el_canal_que_falta(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [
            {**evento(), "senal": "ESPN3", "canal": "62"},
            {**evento(local="Liverpool", visitante="Sunderland"), "senal": "ESPN 3"},
            {**evento(local="Aurora", visitante="Blooming"), "canal": "62"},
            {**evento(local="Tottenham", visitante="Fulham"), "senal": "ESPN9"},   # señal que nadie numeró: no se adivina
        ]
        por_titulo = {e["titulo"]: e for e in ia.eventos_del_feed([p])}
        self.assertEqual(por_titulo["Liverpool vs Sunderland"]["canal"], "62")
        self.assertEqual(por_titulo["Aurora vs Blooming"]["senal"], "ESPN3")
        self.assertEqual(por_titulo["Tottenham vs Fulham"]["canal"], "")

    def test_si_la_hora_se_mueve_se_conserva_el_canal_del_anuncio_anterior(self):
        viejo = self.pub(id="viejo", dia=26, hora=1)
        viejo["imagenes"][0]["ia_eventos"] = [{**evento(hora="15:20"), "senal": "ESPN3", "canal": "62"}]
        nuevo = self.pub(id="nuevo", dia=27, hora=1)
        nuevo["imagenes"][0]["ia_eventos"] = [evento(hora="15:30")]   # el afiche nuevo no dice por dónde
        [e] = ia.eventos_del_feed([viejo, nuevo])
        self.assertEqual((e["hora_anterior"], e["senal"], e["canal"]), ("15:20", "ESPN3", "62"))

    def test_el_mismo_partido_en_dos_afiches_junta_su_canal(self):
        a, b = self.pub(id="a", dia=26), self.pub(id="b", dia=27)
        a["imagenes"][0]["ia_eventos"] = [{**evento(), "senal": "ESPN2", "canal": "61"}]
        b["imagenes"][0]["ia_eventos"] = [evento()]
        [e] = ia.eventos_del_feed([a, b])
        self.assertEqual((e["senal"], e["canal"]), ("ESPN2", "61"))

    def test_los_afiches_leidos_con_version_vieja_se_leen_otra_vez(self):
        p = self.pub(texto="Premier League por ESPN2 y ESPN3")
        p["imagenes"][0]["ia_eventos"] = [evento()]          # sin "ia_version": lectura vieja, sin señal
        falso = Falso([{**evento(), "senal": "ESPN2"}])
        self.leer(falso, [p])
        self.leer(falso, [p])
        self.assertEqual(len(falso.pedidos), 1)               # una sola vez más
        self.assertEqual(p["imagenes"][0]["ia_version"], ia.VERSION_IA)

    def test_los_afiches_sin_eventos_no_se_releen(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = []
        falso = Falso()
        self.leer(falso, [p])
        self.assertEqual(falso.pedidos, [])

    def test_con_dia_pero_sin_hora(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [evento(hora="")]
        [e] = ia.eventos_del_feed([p])
        self.assertFalse(e["hora_confirmada"])
        self.assertEqual(e["inicio_unix"], int(bo(29).timestamp()))

    def test_la_hora_sale_del_fixture(self):
        fixture = self.pub(id="fixture")
        fixture["imagenes"][0]["ia_eventos"] = [evento()]
        programa = self.pub(texto="¿Bolívar vs Always Ready, la final adelantada?", id="programa")
        analisis = {**evento(hora="", local="", visitante=""), "titulo": "Galácticos: Bolívar vs Always Ready"}
        otro = evento(hora="", local="Aurora", visitante="The Strongest")
        programa["imagenes"][0]["ia_eventos"] = [analisis, otro]
        titulos = [(e["titulo"], e["hora_confirmada"]) for e in ia.eventos_del_feed([fixture, programa])]
        self.assertEqual(titulos, [("Aurora vs The Strongest", False), ("Bolívar vs Always Ready", True)])

    def test_distingue_partidos_de_programas(self):
        p = self.pub()
        programa = {**evento(local="", visitante=""), "titulo": "Deporteros"}
        p["imagenes"][0]["ia_eventos"] = [evento(), programa, evento(hora="19:00", local="Aurora", visitante="")]
        tipos = {e["titulo"]: e["tipo"] for e in ia.eventos_del_feed([p])}
        self.assertEqual(tipos, {"Bolívar vs Always Ready": "partido", "Deporteros": "programa"})

    def test_descarta_fechas_imposibles(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [evento(fecha="2026-02-30"), evento(fecha="2027-05-01"),
                                          evento(hora="tarde")]
        self.assertEqual(ia.eventos_del_feed([p]), [])


class TextoYVideos(Base):
    def test_publicacion_sin_imagen_se_lee_por_su_texto(self):
        p = {**self.pub(texto="Bolívar vs Always Ready, sábado 29 a las 17:15"), "imagenes": []}
        falso = Falso([evento()])
        self.leer(falso, [p])
        self.leer(falso, [p])
        self.assertEqual(len(falso.pedidos), 1)
        self.assertEqual([x["type"] for x in falso.pedidos[0]["input"]], ["text"])
        [e] = ia.eventos_del_feed([p])
        self.assertEqual(e["titulo"], "Bolívar vs Always Ready")

    def test_miniatura_de_video_se_lee_como_imagen(self):
        p = {**self.pub(texto="EN VIVO hoy 19:00"), "imagenes": [],
             "video": {"miniatura": {"archivo": "media/a.jpg", "texto_ocr": ""}}}
        falso = Falso([evento(fecha="2026-11-27", hora="19:00")])
        self.leer(falso, [p])
        self.assertEqual([x["type"] for x in falso.pedidos[0]["input"]], ["text", "image"])
        self.assertEqual(len(ia.eventos_del_feed([p])), 1)

    def test_el_mismo_partido_sale_una_sola_vez(self):
        a, b = self.pub(id="a"), self.pub(id="b")
        a["imagenes"][0]["ia_eventos"] = [evento()]
        b["imagenes"][0]["ia_eventos"] = [{**evento(), "canal": "5"}]
        [e] = ia.eventos_del_feed([a, b])
        self.assertEqual(e["canal"], "5")


    def test_nombres_abreviados_no_duplican_el_partido(self):
        a, b, c = self.pub(id="a"), self.pub(id="b"), self.pub(id="c")
        a["imagenes"][0]["ia_eventos"] = [evento(local="Betis", visitante="Rayo Vallecano")]
        b["imagenes"][0]["ia_eventos"] = [evento(local="Betis", visitante="R.Vallecano")]
        c["imagenes"][0]["ia_eventos"] = [evento(local="Rayo Vallecano", visitante="Real Betis")]
        [e] = ia.eventos_del_feed([a, b, c])
        self.assertEqual(e["titulo"], "Real Betis vs Rayo Vallecano")  # conserva el nombre más completo

    def test_dos_partidos_a_la_misma_hora_no_se_mezclan(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [evento(local="Betis", visitante="Rayo Vallecano"),
                                          evento(local="Málaga", visitante="Athletic Club")]
        self.assertEqual(len(ia.eventos_del_feed([p])), 2)


    def test_si_cambia_la_hora_vale_el_anuncio_mas_nuevo(self):
        viejo, nuevo = self.pub(id="v", dia=25), self.pub(id="n", dia=27)
        viejo["imagenes"][0]["ia_eventos"] = [evento(hora="17:15")]
        nuevo["imagenes"][0]["ia_eventos"] = [evento(hora="20:00")]
        [e] = ia.eventos_del_feed([viejo, nuevo])
        self.assertEqual(e["fecha"][11:16], "20:00")
        self.assertTrue(e["hora_cambiada"])
        self.assertEqual(e["hora_anterior"], "17:15")

    def test_categoria_y_estadio_se_guardan(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [{**evento(), "categoria": "Futbol", "estadio": "Hernando Siles"}]
        [e] = ia.eventos_del_feed([p])
        self.assertEqual((e["categoria"], e["estadio"]), ("futbol", "Hernando Siles"))


    def resultado(self, local, visitante, a, b, **extra):
        return {**evento(hora="", local=local, visitante=visitante), "estado": "finalizado",
                "marcador_local": a, "marcador_visitante": b, **extra}

    def test_el_resultado_final_se_une_al_partido_anunciado(self):
        fixture, final = self.pub(id="f", dia=26), self.pub(id="r", dia=29, hora=21)
        fixture["imagenes"][0]["ia_eventos"] = [evento(local="Bolívar", visitante="Always Ready")]
        # el afiche del resultado trae los equipos al revés y un nombre abreviado
        final["imagenes"][0]["ia_eventos"] = [self.resultado("Always Ready", "Bolivar", "0", "2")]
        [e] = ia.eventos_del_feed([fixture, final])
        self.assertEqual((e["estado"], e["marcador_local"], e["marcador_visitante"]), ("finalizado", 2, 0))
        self.assertTrue(e["hora_confirmada"])
        self.assertEqual(e["fecha"][11:16], "17:15")

    def test_resultado_sin_partido_anunciado_queda_solo(self):
        final = self.pub(id="r", dia=29)
        final["imagenes"][0]["ia_eventos"] = [self.resultado("Aurora", "Blooming", "1", "1")]
        [e] = ia.eventos_del_feed([final])
        self.assertEqual((e["estado"], e["marcador_local"]), ("finalizado", 1))
        self.assertFalse(e["hora_confirmada"])

    def test_marcador_incompleto_no_cuenta_como_finalizado(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [self.resultado("Aurora", "Blooming", "1", "")]
        [e] = ia.eventos_del_feed([p])
        self.assertEqual((e["estado"], e["marcador_local"]), ("programado", None))


class Tablas(Base):
    TABLA = {"competencia": "Liga", "grupo": "", "filas": [
        {"posicion": str(i), "equipo": n, "puntos": str(30 - i), "jugados": "10"}
        for i, n in enumerate(["Bolívar", "Aurora", "Blooming"], 1)]}

    def respuesta(self, tablas):
        return {"outputs": [{"type": "text", "text": json.dumps({"eventos": [], "tablas": tablas})}]}

    def test_lee_y_publica_la_tabla_mas_nueva(self):
        vieja, nueva = self.pub(texto="Tabla de posiciones", dia=25, id="v"), self.pub(texto="Tabla de posiciones", dia=26, id="n")
        otra = {**self.TABLA, "filas": [{**f, "puntos": str(int(f["puntos"]) + 3)} for f in self.TABLA["filas"]]}
        for p, tabla in ((vieja, self.TABLA), (nueva, otra)):
            self.leer(Falso(respuesta=self.respuesta([tabla])), [p])
        [t] = ia.tablas_del_feed([vieja, nueva])
        self.assertEqual(t["publicacion"], "n")
        self.assertEqual([(f["posicion"], f["equipo"], f["puntos"]) for f in t["filas"]][0], (1, "Bolívar", 32))

    def test_filas_invalidas_o_pocas_se_descartan(self):
        p = self.pub()
        p["imagenes"][0]["ia_tablas"] = [{**self.TABLA, "filas": self.TABLA["filas"][:2]}]
        self.assertEqual(ia.tablas_del_feed([p]), [])

    def test_vuelve_a_leer_las_tablas_ya_analizadas_antes_una_sola_vez(self):
        vieja = self.pub(texto="Tabla de posiciones", dia=10)       # leída sin soporte de tablas
        vieja["imagenes"][0]["ia_eventos"] = []
        sin_tabla = self.pub(texto="Feliz día", dia=10, id="x")
        sin_tabla["imagenes"][0]["ia_eventos"] = []
        falso = Falso(respuesta=self.respuesta([self.TABLA]))
        self.leer(falso, [vieja, sin_tabla])
        self.leer(falso, [vieja, sin_tabla])
        self.assertEqual(len(falso.pedidos), 1)
        self.assertEqual(vieja["imagenes"][0]["ia_version"], ia.VERSION_IA)
        self.assertEqual(len(ia.tablas_del_feed([vieja])), 1)


class Alineaciones(Base):
    def jugadores(self, n=11):
        return [{"numero": str(i), "nombre": f"Jugador {i}", "rol": "capitan" if i == 1 else ""} for i in range(1, n + 1)]

    def alineacion(self, local="Real Tomayapo", visitante="ABB"):
        return {"local": local, "visitante": visitante, "dt_local": "Jorge Alfonso", "dt_visitante": "Jaime Jemio",
                "jugadores_local": self.jugadores(), "jugadores_visitante": self.jugadores()}

    def test_se_pega_al_partido_del_dia_y_acomoda_los_lados(self):
        fixture, once = self.pub(id="f", dia=26), self.pub(id="o", dia=29, texto="Onceno inicial")
        fixture["imagenes"][0]["ia_eventos"] = [evento(local="ABB", visitante="Real Tomayapo", fecha="2026-11-29", hora="15:00")]
        once["imagenes"][0]["ia_alineaciones"] = [self.alineacion()]  # la imagen traía primero a Real Tomayapo
        [e] = ia.eventos_del_feed([fixture, once], ia.canon_de([fixture, once]))
        self.assertEqual(e["fecha"][11:16], "15:00")
        self.assertEqual(e["alineacion"]["dt_local"], "Jaime Jemio")        # ABB es el local del partido
        self.assertEqual(len(e["alineacion"]["jugadores_local"]), 11)
        self.assertEqual(e["alineacion"]["jugadores_local"][0]["rol"], "capitan")

    def test_sin_partido_anunciado_se_crea_uno(self):
        once = self.pub(id="o", dia=29, texto="Onceno inicial")
        once["imagenes"][0]["ia_alineaciones"] = [self.alineacion(local="ABB", visitante="Real Tomayapo")]
        [e] = ia.eventos_del_feed([once], ia.canon_de([once]))
        self.assertFalse(e["hora_confirmada"])
        self.assertEqual(e["titulo"], "ABB vs Real Tomayapo")
        self.assertIn("alineacion", e)

    def test_una_alineacion_incompleta_se_descarta(self):
        once = self.pub(id="o", dia=29)
        once["imagenes"][0]["ia_alineaciones"] = [{**self.alineacion(), "jugadores_local": self.jugadores(3)}]
        self.assertEqual(ia.eventos_del_feed([once]), [])

    def test_vuelve_a_leer_los_onces_ya_analizados_con_la_version_anterior(self):
        vieja = self.pub(texto="Onceno inicial de ABB", dia=25)
        vieja["imagenes"][0].update(ia_eventos=[], ia_version=2)
        falso = Falso(respuesta={"outputs": [{"type": "text", "text": json.dumps(
            {"eventos": [], "tablas": [], "alineaciones": [self.alineacion()]})}]})
        self.leer(falso, [vieja])
        self.leer(falso, [vieja])
        self.assertEqual(len(falso.pedidos), 1)
        self.assertEqual(vieja["imagenes"][0]["ia_version"], ia.VERSION_IA)
        self.assertEqual(len(vieja["imagenes"][0]["ia_alineaciones"]), 1)


class Nombres(Base):
    def test_un_solo_nombre_por_equipo(self):
        a, b, c = self.pub(id="a"), self.pub(id="b"), self.pub(id="c")
        a["imagenes"][0]["ia_eventos"] = [evento(local="Betis", visitante="Rayo Vallecano")]
        b["imagenes"][0]["ia_eventos"] = [evento(local="Betis", visitante="R.Vallecano", fecha="2026-12-06")]
        c["imagenes"][0]["ia_eventos"] = [evento(local="Real Betis", visitante="Elche", fecha="2026-12-01")]
        canon = ia.canon_de([a, b, c])
        eventos = ia.eventos_del_feed([a, b, c], canon)
        self.assertEqual([e["titulo"] for e in eventos],
                         ["Betis vs Rayo Vallecano", "Betis vs Elche", "Betis vs Rayo Vallecano"])

    def test_manda_el_nombre_de_la_lista_a_mano(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [evento(local="ATL. Madrid", visitante="Elche")]
        canon = ia.canon_de([p], [["Atlético de Madrid", "Atletico Madrid", "ATL. Madrid"]])
        self.assertEqual(ia.eventos_del_feed([p], canon)[0]["local"], "Atlético de Madrid")


class Confusiones(Base):
    """Casos reales: un resultado de Sub-19 no debe pegarse al partido de primera división."""

    def resultado(self, local, visitante, a, b, **extra):
        return {**evento(hora="", local=local, visitante=visitante), "estado": "finalizado",
                "marcador_local": a, "marcador_visitante": b, **extra}

    def test_un_resultado_juvenil_no_se_pega_al_partido_de_primera(self):
        fixture, juvenil = self.pub(id="f", dia=26), self.pub(id="j", dia=29, hora=12)
        fixture["imagenes"][0]["ia_eventos"] = [evento(local="Bolívar", visitante="Always Ready", fecha="2026-11-29")]
        juvenil["imagenes"][0]["ia_eventos"] = [
            self.resultado("ABB", "Bolívar", "2", "4", competencia="Liga Nacional Sub-19", fecha="2026-11-29")]
        eventos = ia.eventos_del_feed([fixture, juvenil])
        primera = next(e for e in eventos if e["titulo"] == "Bolívar vs Always Ready")
        self.assertEqual((primera["estado"], primera["marcador_local"]), ("programado", None))

    def test_un_resultado_publicado_antes_del_partido_no_es_de_ese_partido(self):
        fixture, antes = self.pub(id="f", dia=26), self.pub(id="a", dia=29, hora=11)   # el partido es 17:15
        fixture["imagenes"][0]["ia_eventos"] = [evento(local="Bolívar", visitante="Always Ready", fecha="2026-11-29")]
        antes["imagenes"][0]["ia_eventos"] = [self.resultado("Bolívar", "Always Ready", "4", "2", fecha="2026-11-29")]
        primera = next(e for e in ia.eventos_del_feed([fixture, antes]) if e["hora_confirmada"])
        self.assertEqual(primera["estado"], "programado")

    def test_el_partido_de_otra_categoria_no_cuenta_como_cambio_de_hora(self):
        pro, juvenil = self.pub(id="p", dia=26), self.pub(id="j", dia=27)
        pro["imagenes"][0]["ia_eventos"] = [evento(local="Bolívar", visitante="Always Ready", hora="17:15")]
        juvenil["imagenes"][0]["ia_eventos"] = [
            evento(local="Bolívar", visitante="Always Ready", hora="09:00", competencia="Liga Nacional Sub-17")]
        self.assertEqual(len(ia.eventos_del_feed([pro, juvenil])), 2)


    def test_un_afiche_con_el_dia_mal_escrito_no_duplica_el_partido(self):
        # El fixture dice "Miércoles 3" (el miércoles es 2); otras dos publicaciones dicen el 2.
        fixture, otra, hoy = self.pub(id="f", dia=26), self.pub(id="o", dia=26, hora=2), self.pub(id="h", dia=28)
        fixture["imagenes"][0]["ia_eventos"] = [evento(local="Oriente Petrolero", visitante="Bolívar",
                                                       fecha="2026-11-30", hora="20:30", categoria="futbol")]
        for p in (otra, hoy):
            p["imagenes"][0]["ia_eventos"] = [evento(local="Oriente Petrolero", visitante="Bolívar",
                                                     fecha="2026-11-29", hora="20:30", categoria="futbol")]
        [e] = ia.eventos_del_feed([fixture, otra, hoy])
        self.assertEqual(e["fecha"], "2026-11-29T20:30-04:00")

    def test_una_inicial_vale_por_la_palabra(self):
        self.assertTrue(ia.mismo_equipo("O. Petrolero", "Oriente Petrolero"))
        self.assertFalse(ia.mismo_equipo("R. Potosí", "Nacional Potosí"))

    def test_la_ciudad_abreviada_vale_por_la_ciudad(self):
        self.assertTrue(ia.mismo_equipo("La Salle Cbba", "La Salle (Cochabamba)"))
        self.assertTrue(ia.mismo_equipo("La Salle (Tarija)", "La Salle Tarija"))
        self.assertFalse(ia.mismo_equipo("La Salle Cbba", "La Salle (Tarija)"))

    def test_las_00_00_son_hora_por_confirmar(self):
        p = self.pub()
        p["imagenes"][0]["ia_eventos"] = [evento(fecha="2026-11-29", hora="00:00")]
        [e] = ia.eventos_del_feed([p])
        self.assertFalse(e["hora_confirmada"])

    def test_una_serie_de_basquet_en_dias_seguidos_se_conserva(self):
        a, b = self.pub(id="a", dia=26), self.pub(id="b", dia=27)
        a["imagenes"][0]["ia_eventos"] = [evento(local="San José", visitante="Los Amigos", fecha="2026-11-28",
                                                 hora="20:00", categoria="basquet")]
        b["imagenes"][0]["ia_eventos"] = [evento(local="San José", visitante="Los Amigos", fecha="2026-11-29",
                                                 hora="20:00", categoria="basquet")]
        self.assertEqual(len(ia.eventos_del_feed([a, b])), 2)

class Posiciones(Base):
    def test_trae_ganados_empatados_goles_y_diferencia(self):
        p = self.pub()
        filas = [{"posicion": str(i), "equipo": e, "puntos": str(30 - i), "jugados": "27", "ganados": "9", "empatados": "3",
                  "perdidos": "", "goles_favor": "40", "goles_contra": "20", "diferencia": d}
                 for i, (e, d) in enumerate([("Bolívar", "+36"), ("Always Ready", "−5"), ("Aurora", "")], 1)]
        p["imagenes"][0]["ia_tablas"] = [{"tipo": "posiciones", "competencia": "Liga Boliviana", "grupo": "", "filas": filas}]
        [t] = ia.tablas_del_feed([p])
        a, b, c = t["filas"]
        self.assertEqual((a["ganados"], a["empatados"], a["goles_favor"], a["goles_contra"], a["diferencia"]), (9, 3, 40, 20, 36))
        self.assertEqual(b["diferencia"], -5)
        self.assertNotIn("perdidos", a)
        self.assertNotIn("diferencia", c)


class Goleadores(Base):
    TABLA = [{"posicion": str(i), "jugador": n, "equipo": "Bolívar", "puntos": str(20 - i), "jugados": ""}
             for i, n in enumerate(["Enrique Triverio", "Juan Fajardo", "Willie Barbosa"], 1)]

    def test_los_goleadores_van_aparte_de_las_posiciones(self):
        p = self.pub()
        p["imagenes"][0]["ia_tablas"] = [{"tipo": "goleadores", "competencia": "Liga Boliviana", "grupo": "", "filas": self.TABLA}]
        self.assertEqual(ia.tablas_del_feed([p]), [])
        [g] = ia.goleadores_del_feed([p])
        self.assertEqual((g["filas"][0]["jugador"], g["filas"][0]["goles"], g["filas"][0]["equipo"]), ("Enrique Triverio", 19, "Bolívar"))

    def test_una_tabla_vieja_de_goleadores_sin_tipo_no_sale_como_posiciones(self):
        p = self.pub(texto="TRIVERIO LIDERA LA TABLA DE ARTILLEROS")
        viejas = [{"posicion": f["posicion"], "equipo": f["jugador"], "puntos": f["puntos"], "jugados": ""} for f in self.TABLA]
        p["imagenes"][0]["ia_tablas"] = [{"competencia": "Liga Boliviana", "grupo": "", "filas": viejas}]
        self.assertEqual(ia.tablas_del_feed([p]), [])
        self.assertEqual(ia.goleadores_del_feed([p])[0]["filas"][0]["jugador"], "Enrique Triverio")

    def test_los_asistentes_van_aparte_de_los_goleadores(self):
        p = self.pub()
        p["imagenes"][0]["ia_tablas"] = [
            {"tipo": "goleadores", "competencia": "Liga Boliviana", "grupo": "", "filas": self.TABLA},
            {"tipo": "asistentes", "competencia": "Liga Boliviana", "grupo": "", "filas": self.TABLA[::-1]}]
        [g] = ia.goleadores_del_feed([p])
        [a] = ia.goleadores_del_feed([p], tipo="asistentes")
        self.assertEqual(len(g["filas"]), 3)
        self.assertEqual(len(a["filas"]), 3)
        self.assertEqual(a["filas"][0]["asistencias"], 19)
        self.assertNotIn("goles", a["filas"][0])
        self.assertEqual(ia.tablas_del_feed([p]), [])

    def test_se_vuelve_a_leer_una_vez_lo_que_hablaba_de_goleadores(self):
        p = self.pub(texto="Tabla de goleadores", dia=25)
        p["imagenes"][0].update(ia_eventos=[], ia_version=3)
        respuesta = {"outputs": [{"type": "text", "text": json.dumps({"eventos": [], "alineaciones": [], "tablas": [
            {"tipo": "goleadores", "competencia": "Liga", "grupo": "", "filas": self.TABLA}]})}]}
        falso = Falso(respuesta=respuesta)
        self.leer(falso, [p])
        self.leer(falso, [p])
        self.assertEqual(len(falso.pedidos), 1)
        self.assertEqual(p["imagenes"][0]["ia_version"], ia.VERSION_IA)


class Torneos(Base):
    def test_un_solo_nombre_por_torneo(self):
        nombres = ["Liga Boliviana", "Liga Boliviana", "Liga Profesional de Fútbol Boliviano", "LaLiga", "LALIGA EA SPORTS",
                   "Liga Nacional Sub-19", "Liga Nacional Sub 19", "Liga Nacional Sub-15", "Liga 1XBET.TV", "La Liga (España)"]
        publicaciones = []
        for i, n in enumerate(nombres):
            p = self.pub(id=str(i))
            p["imagenes"][0]["ia_eventos"] = [evento(competencia=n)]
            publicaciones.append(p)
        canon = ia.canon_torneos(publicaciones)
        self.assertEqual(canon["Liga Profesional de Fútbol Boliviano"], "Liga Boliviana")
        self.assertEqual(canon["LALIGA EA SPORTS"], canon["LaLiga"])
        self.assertEqual(canon["La Liga (España)"], canon["LaLiga"])
        self.assertEqual(canon["Liga 1XBET.TV"], canon["Liga Boliviana"])
        self.assertEqual(canon["Liga Nacional Sub 19"], canon["Liga Nacional Sub-19"])
        self.assertNotEqual(canon["Liga Nacional Sub-19"], canon["Liga Nacional Sub-15"])
        self.assertNotEqual(canon["Liga Nacional Sub-19"], canon["Liga Boliviana"])


class Memoria(Base):
    AHORA = bo(29, 12).timestamp()

    def ev(self, local="Bolívar", visitante="Always Ready", dia=29, hora=17, publicado=None, **extra):
        inicio = bo(dia, hora, 15)
        return {"publicacion": "p", "fuente": "entelgol", "inicio_unix": int(inicio.timestamp()),
                "fecha": inicio.isoformat(timespec="minutes"), "hora_confirmada": True,
                "titulo": f"{local} vs {visitante}", "local": local, "visitante": visitante, "competencia": "Liga",
                "canal": "", "categoria": "futbol", "estadio": "", "estado": "programado",
                "marcador_local": None, "marcador_visitante": None,
                "publicado_unix": int((publicado or bo(26, 1)).timestamp()), **extra}

    def test_un_partido_que_dejo_de_salir_se_sigue_mostrando(self):
        antes = self.ev(alineacion={"dt_local": "X"})
        [e] = ia.conservar_eventos([], [antes], self.AHORA)
        self.assertTrue(e["recordado"])
        self.assertEqual(e["alineacion"], {"dt_local": "X"})

    def test_si_hay_uno_nuevo_del_mismo_partido_manda_el_nuevo(self):
        nuevo = self.ev(hora=20, publicado=bo(28, 9))     # lo movieron a las 20:15
        resultado = ia.conservar_eventos([nuevo], [self.ev()], self.AHORA)
        self.assertEqual([e["fecha"][11:16] for e in resultado], ["20:15"])

    def test_un_nuevo_mas_viejo_no_borra_al_recordado(self):
        nuevo = self.ev(hora=20, publicado=bo(25, 9))
        self.assertEqual(len(ia.conservar_eventos([nuevo], [self.ev()], self.AHORA)), 2)

    def test_otra_categoria_no_reemplaza(self):
        juvenil = self.ev(hora=9, competencia="Liga Nacional Sub-19", publicado=bo(29, 8))
        self.assertEqual(len(ia.conservar_eventos([juvenil], [self.ev()], self.AHORA)), 2)

    def test_los_muy_viejos_se_olvidan(self):
        self.assertEqual(ia.conservar_eventos([], [self.ev(dia=26)], self.AHORA), [])

    def test_un_dato_roto_no_rompe_la_corrida(self):
        self.assertEqual(ia.conservar_eventos([], [{"titulo": "x"}, None], self.AHORA), [])

    def test_los_eventos_sin_equipos_no_se_duplican(self):
        gp = self.ev(local="", visitante="", titulo="GP de Qatar - Carrera", hora=10)
        gp2 = {**gp, "titulo": "GP de Qatar - Carrera 2026", "publicado_unix": gp["publicado_unix"] + 100}
        self.assertEqual(len(ia.conservar_eventos([gp2], [gp], self.AHORA)), 1)


class Reintentos(unittest.TestCase):
    def test_una_clave_invalida_intermitente_se_reintenta(self):
        import unittest.mock as mock
        error = urllib.error.HTTPError("u", 400, "Bad", {}, io.BytesIO(b'{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}'))
        bien = mock.MagicMock()
        bien.__enter__.return_value = io.BytesIO(b'{"ok": true}')
        with mock.patch("urllib.request.urlopen", side_effect=[error, bien]) as abrir, mock.patch("time.sleep"):
            self.assertEqual(ia.pedir_a_gemini("clave", {}), {"ok": True})
        self.assertEqual(abrir.call_count, 2)

    def test_un_error_de_verdad_no_se_reintenta(self):
        import unittest.mock as mock
        error = urllib.error.HTTPError("u", 403, "No", {}, io.BytesIO(b"{}"))
        with mock.patch("urllib.request.urlopen", side_effect=[error]) as abrir, mock.patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                ia.pedir_a_gemini("clave", {})
        self.assertEqual(abrir.call_count, 1)


class ClaveDeLaApi(Base):
    """Error real: tras leer la primera imagen se pisaba la clave y Google rechazaba el resto."""

    def test_todas_las_imagenes_se_piden_con_la_misma_clave(self):
        import unittest.mock as mock
        (self.salida / "media" / "b.jpg").write_bytes(b"otra")
        p = {**self.pub(), "imagenes": [{"archivo": "media/a.jpg", "texto_ocr": ""}, {"archivo": "media/b.jpg", "texto_ocr": ""},
                                          {"archivo": "media/a.jpg", "texto_ocr": ""}]}
        claves = []

        def falso(clave, cuerpo):
            claves.append(clave)
            return {"outputs": [{"type": "text", "text": json.dumps({"eventos": [], "tablas": [], "alineaciones": []})}]}

        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "clave-de-prueba"}), mock.patch.object(ia, "pedir_a_gemini", falso):
            ia.leer_afiches(self.salida, [p], {"ia": {"pausa_seg": 0}}, ahora=bo(27, 15).timestamp())
        self.assertEqual(claves, ["clave-de-prueba"] * 3)


class ColaTrabada(Base):
    """Casos reales: tres imágenes fallaban siempre y dejaban sin leer a las demás."""

    def setUp(self):
        super().setUp()
        import unittest.mock as mock
        parche = mock.patch.object(ia, "FALLOS_VALIDOS_DESDE", 0)   # las fechas de estas pruebas son anteriores a la real
        parche.start()
        self.addCleanup(parche.stop)
        (self.salida / "media" / "mala.jpg").write_bytes(b"mala")
        self.mala = {"archivo": "media/mala.jpg", "texto_ocr": ""}
        self.buena = {"archivo": "media/a.jpg", "texto_ocr": ""}
        self.p = {**self.pub(), "imagenes": [self.mala, self.buena]}
        self.vistas = []

    def pedir(self, cuerpo):
        import base64
        imagen = base64.b64decode(cuerpo["input"][1]["data"])
        self.vistas.append(imagen)
        if imagen == b"mala":
            raise ConnectionError("rechazada")
        return {"outputs": [{"type": "text", "text": json.dumps({"eventos": []})}]}

    def correr(self, ahora):
        ia.leer_afiches(self.salida, [self.p], {"ia": {"pausa_seg": 0}}, pedir=self.pedir, ahora=ahora)

    def test_una_imagen_que_siempre_falla_se_aparta_y_las_demas_siguen(self):
        base = bo(27, 15).timestamp()
        for corrida in range(3):
            self.correr(base + corrida * 3600)
        self.assertEqual(self.mala["ia_fallos"], 3)
        self.assertIn("ia_eventos", self.buena)
        self.vistas.clear()
        self.correr(base + 4 * 3600)
        self.assertEqual(self.vistas, [])          # ya no se insiste con la mala

    def test_se_vuelve_a_probar_pasados_dos_dias(self):
        base = bo(27, 15).timestamp()
        for corrida in range(3):
            self.correr(base + corrida * 3600)
        self.vistas.clear()
        self.correr(base + 3 * 86400)
        self.assertEqual(self.vistas, [b"mala"])
        self.assertEqual(self.mala["ia_fallos"], 4)

    def test_los_fallos_contados_antes_del_arreglo_de_la_clave_no_cuentan(self):
        self.mala.update(ia_fallos=3, ia_fallo_unix=1000)       # de cuando la clave se pisaba
        ia.FALLOS_VALIDOS_DESDE = 5000
        self.correr(bo(27, 15).timestamp())
        self.assertIn(b"mala", self.vistas)

    def test_si_un_dia_se_lee_se_borra_el_conteo(self):
        self.mala.update(ia_fallos=2, ia_fallo_unix=1)
        (self.salida / "media" / "mala.jpg").write_bytes(b"ahora buena")
        self.correr(bo(27, 15).timestamp())
        self.assertNotIn("ia_fallos", self.mala)


class Escudos(Base):
    def test_nombres(self):
        self.assertEqual(ia.clave_equipo("CDT. Real Oruro"), "real oruro")
        self.assertEqual(ia.clave_equipo("A.B.B."), "abb")

    def test_publica_los_guardados(self):
        fijos = self.salida / "fijos"
        fijos.mkdir()
        (fijos / "bolivar.png").write_bytes(b"png")
        (fijos / "equipos.json").write_text(
            json.dumps([{"archivo": "bolivar.png", "nombres": ["Bolívar"]}]), encoding="utf-8")
        [bolivar] = ia.publicar_escudos(self.salida, "https://x/datos/", fijos)
        self.assertEqual(bolivar["url"], "https://x/datos/escudos/bolivar.png")
        self.assertTrue((self.salida / "escudos" / "bolivar.png").exists())

    def test_sin_escudos_no_falla(self):
        self.assertEqual(ia.publicar_escudos(self.salida, "https://x/", self.salida / "no-existe"), [])


if __name__ == "__main__":
    unittest.main()
