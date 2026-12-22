"""Partido, programa o votación, con los textos reales de las publicaciones."""
import unittest
from datetime import datetime

import agenda_ia as ia
import programas


def pub(texto, eventos, id="p", dia=20, hora=10, video=False):
    p = {"id": id, "fuente": "entelgol", "texto": texto, "imagenes": [],
         "fecha_unix": int(datetime(2026, 12, dia, hora, tzinfo=ia.TZ_BO).timestamp()), "ia_eventos": eventos}
    if video:
        p["video"] = {"miniatura": None}
    return p


def ev(titulo="", local="", visitante="", fecha="2026-12-20", hora="", **extra):
    return {"titulo": titulo, "local": local, "visitante": visitante, "fecha": fecha, "hora": hora,
            "competencia": "", "canal": "", **extra}


GALACTICOS = ("Este domingo se juega una final decisiva entre ABB y Mineros. Toda la previa estará en "
              "GALÁCTICOS, este domingo a las 22:00 por Entel Gol, canal 56. #Galácticos")
DEPORTEROS = "¡ABB se queda en primera división! 🔥 📺 HOY no te pierdas #Deporteros en Entel Gol a partir de las 22:30 hrs"


class Clasificar(unittest.TestCase):
    def test_un_programa_que_habla_de_un_partido_no_es_el_partido(self):
        [e] = ia.eventos_del_feed([pub(GALACTICOS, [ev(local="ABB", visitante="Mineros", hora="22:00", canal="56")])])
        self.assertEqual((e["tipo"], e["programa"], e["tema"]), ("programa", "Galácticos", "ABB vs Mineros"))
        self.assertEqual((e["local"], e["titulo"]), ("", "Galácticos: ABB vs Mineros"))

    def test_el_partido_de_ese_mismo_anuncio_sigue_siendo_partido(self):
        [e] = ia.eventos_del_feed([pub(GALACTICOS, [ev(local="ABB", visitante="Mineros", hora="15:00")])])
        self.assertEqual((e["tipo"], e["local"]), ("partido", "ABB"))

    def test_titulo_vago_se_llama_como_el_programa(self):
        [e] = ia.eventos_del_feed([pub(DEPORTEROS, [ev("¡ABB se queda en primera!", hora="22:30")])])
        self.assertEqual((e["programa"], e["titulo"]), ("Deporteros", "Deporteros: ¡ABB se queda en primera!"))
        self.assertTrue(e["descripcion"])

    def test_una_votacion_no_es_un_partido_y_sale_una_vez(self):
        texto = "OCTAVOS DE FINAL | The Strongest 🆚 ABB 🗳️ Vota así ⏰ hasta el 20 de diciembre #QueGolazo"
        [e] = ia.eventos_del_feed([pub(texto, [ev(local="The Strongest", visitante="ABB"), ev(local="Aurora", visitante="Real Oruro")])])
        self.assertEqual((e["tipo"], e["programa"], e["local"]), ("votacion", "Qué Golazo", ""))
        self.assertEqual(sorted(e["cruces"]), ["Aurora vs Real Oruro", "The Strongest vs ABB"])

    def test_vota_por_el_jugador_no_esconde_un_partido_con_hora_o_resultado(self):
        texto = "Vota por la figura del partido Bolívar vs Aurora"
        eventos = ia.eventos_del_feed([pub(texto, [
            ev(local="Bolívar", visitante="Aurora", hora="19:00"),
            ev(local="Blooming", visitante="Guabirá", fecha="2026-12-19", estado="finalizado", marcador_local="1", marcador_visitante="0")])])
        self.assertEqual({e["tipo"] for e in eventos}, {"partido"})

    def test_clips_y_declaraciones_no_son_eventos(self):
        clip = pub("En el último programa Los Galácticos analizaron el descenso", [ev("Los Galácticos: ABB vs Mineros")], video=True)
        dichos = pub("Machado habló postpartido", [ev("San Antonio: Declaraciones de Cristian Machado")], id="q", video=True)
        self.assertEqual(ia.eventos_del_feed([clip, dichos]), [])

    def test_futbol_virtual(self):
        [e] = ia.eventos_del_feed([pub("Final de la ENTEL Liga del Dragón #eFootball", [ev(local="Marco", visitante="Fernan", hora="19:00")])])
        self.assertEqual((e["tipo"], e["categoria"]), ("partido", "esports"))

    def test_resultado_publicado_antes_de_empezar_no_vale(self):
        [e] = ia.eventos_del_feed([pub("ABB vs Mineros 15:00", [
            ev(local="ABB", visitante="Mineros", hora="15:00", estado="finalizado", marcador_local="0", marcador_visitante="0")])])
        self.assertEqual((e["estado"], e["marcador_local"]), ("programado", None))

    def test_la_ia_puede_nombrar_un_programa_nuevo(self):
        [e] = ia.eventos_del_feed([pub("Esta noche estreno", [
            ev("Zona Mixta: fichajes", hora="21:00", tipo="programa", programa="Zona Mixta", conductores="Ana, Luis")])])
        self.assertEqual((e["programa"], e["tema"], e["conductores"]), ("Zona Mixta", "fichajes", "Ana, Luis"))
        self.assertNotIn("tipo_ia", e)


class Resultados(unittest.TestCase):
    def leer(self, *finales):
        """El partido de las 19:00 y sus resultados: (hora de publicación, goles local, goles visitante)."""
        anuncio = pub("Mineros vs ABB 19:00", [ev(local="Mineros", visitante="ABB", hora="19:00")], id="a")
        otras = [pub("marcador", [ev(local="Mineros", visitante="ABB", estado="finalizado", marcador_local=str(a), marcador_visitante=str(b))],
                     id=f"r{i}", hora=h) for i, (h, a, b) in enumerate(finales)]
        return [(e["estado"], e["marcador_local"], e["marcador_visitante"]) for e in ia.eventos_del_feed([anuncio, *otras])]

    def test_un_marcador_parcial_no_es_el_resultado(self):
        self.assertEqual(self.leer((20, 1, 0)), [("programado", None, None)])
        self.assertEqual(self.leer((20, 1, 0), (21, 1, 4)), [("finalizado", 1, 4)])

    def test_gana_el_resultado_que_dicen_mas_publicaciones(self):
        self.assertEqual(self.leer((21, 1, 4), (22, 1, 4), (23, 2, 7)), [("finalizado", 1, 4)])


    def test_deportivo_a_secas_no_es_deportivo_mineros(self):
        self.assertFalse(ia.mismo_equipo("Deportivo", "Deportivo Mineros"))
        self.assertTrue(ia.mismo_equipo("Mineros", "CD Mineros de Potosí"))
        eventos = ia.eventos_del_feed([pub("Copa del Rey", [ev(local="Deportivo", visitante="Real Madrid", hora="16:00"),
                                                            ev(local="Deportivo La Coruña", visitante="Real Madrid", hora="16:00")])])
        self.assertEqual([e["local"] for e in eventos], ["Deportivo La Coruña"])


class Unir(unittest.TestCase):
    def test_la_misma_emision_sale_una_vez_con_el_tema_mas_nuevo(self):
        eventos = ia.eventos_del_feed([
            pub("Balance 2027 en GALÁCTICOS, a las 22:00", [ev("Galácticos", hora="22:00", canal="56", senal="Entel Gol")], id="a", dia=18),
            pub(GALACTICOS, [ev("Galácticos: ABB vs Mineros", hora="22:00")], id="b")])
        self.assertEqual([(e["titulo"], e["canal"]) for e in eventos], [("Galácticos: ABB vs Mineros", "56")])

    def test_dos_emisiones_del_mismo_dia_son_dos(self):
        eventos = ia.eventos_del_feed([pub("Deporteros", [ev("Deporteros: especial", hora="13:00"), ev("Deporteros", hora="22:30")])])
        self.assertEqual(len(eventos), 2)

    def test_canal_y_hora_habituales(self):
        eventos = ia.eventos_del_feed([
            pub("a", [ev("Deporteros: a", hora="22:30", fecha="2026-12-14", canal="56", senal="Entel Gol")], id="a", dia=14),
            pub("b", [ev("Deporteros: b", hora="22:30", fecha="2026-12-15", canal="56", senal="Entel Gol")], id="b", dia=15),
            pub("c", [ev("Deporteros: c", fecha="2026-12-18")], id="c", dia=18)])
        ultimo = eventos[-1]
        self.assertEqual((ultimo["canal"], ultimo["hora_habitual"], ultimo["hora_confirmada"]), ("56", "22:30", False))


class Previos(unittest.TestCase):
    def test_lo_guardado_antes_se_corrige_y_no_vuelve_como_recordado(self):
        p = pub("VOTA POR TU GOL FAVORITO, QUÉ GOLAZO", [ev(local="Aurora", visitante="Real Oruro", fecha="2026-12-24")], dia=21)
        base = {"publicacion": "p", "fuente": "entelgol", "inicio_unix": int(datetime(2026, 12, 24, tzinfo=ia.TZ_BO).timestamp()),
                "fecha": "2026-12-24T00:00-04:00", "hora_confirmada": False, "estado": "programado", "competencia": "Qué Golazo"}
        viejos = [{**base, "tipo": "partido", "titulo": "Aurora vs Real Oruro", "local": "Aurora", "visitante": "Real Oruro"}, None, {}]
        nuevos = ia.eventos_del_feed([p])
        final = ia.conservar_eventos(nuevos, programas.limpiar_previos(viejos, [p]), p["fecha_unix"])
        self.assertEqual([(e["tipo"], e.get("recordado")) for e in final], [("votacion", None)])


if __name__ == "__main__":
    unittest.main()
