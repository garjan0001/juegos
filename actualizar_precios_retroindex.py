#!/usr/bin/env python3
"""Actualiza los precios de data/juegos.json con la API de Retro Index.

Uso (GitHub Actions):
  RETROINDEX_API_KEY  clave de la API (guardada en Secrets, nunca en el código)
  RETROINDEX_MODO     "prueba" (un solo juego, no escribe nada) o "completo"

Cuota: cada ficha devuelta gasta 1 de las 1.000 semanales. La primera vez
se busca cada juego con limite=3 (máximo ~3 por juego) y se guarda su
retroindex_url; en las siguientes semanas se pide esa ficha concreta y
gasta solo 1 por juego. Como mucho una petición por segundo.
"""

import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

API = "https://retroindex.es/api/v1"
USER_AGENT = "MisJuegos/1.0"
LIMITE_BUSQUEDA = 3
PAUSA_SEGUNDOS = 1.1

CONSOLAS = {
    "playstation": "ps1",
    "playstation 1": "ps1",
    "ps1": "ps1",
    "playstation 2": "ps2",
    "ps2": "ps2",
    "playstation 3": "ps3",
    "ps3": "ps3",
    "playstation 4": "ps4",
    "ps4": "ps4",
    "playstation 5": "ps5",
    "ps5": "ps5",
}

CLAVES_TITULO = ("titulo", "nombre", "title", "name", "juego")
CLAVES_URL = ("url", "enlace", "ficha_url", "url_ficha", "link", "href")
CLAVES_LISTA = ("resultados", "fichas", "items", "data", "results", "juegos")
CLAVES_FECHA = ("fecha_tasacion", "tasacion", "fecha", "actualizado", "updated_at")


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.lower().replace("&", " and ")
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    return " ".join(texto.split())


def pedir(clave, ruta, parametros=None):
    url = API + ruta
    if parametros:
        url += "?" + urllib.parse.urlencode(parametros)
    peticion = urllib.request.Request(
        url,
        headers={"X-API-Key": clave, "User-Agent": USER_AGENT,
                 "Accept": "application/json"},
    )
    with urllib.request.urlopen(peticion, timeout=30) as respuesta:
        return json.loads(respuesta.read().decode("utf-8"))


def extraer_fichas(payload):
    """La respuesta puede ser una lista o un dict con la lista dentro."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for clave in CLAVES_LISTA:
            if isinstance(payload.get(clave), list):
                return payload[clave]
        # Una ficha suelta (respuesta de /ficha)
        if any(k in payload for k in CLAVES_TITULO + CLAVES_URL):
            return [payload]
        for valor in payload.values():
            if isinstance(valor, list) and valor and isinstance(valor[0], dict):
                return valor
    return []


def campo(ficha, claves):
    for clave in claves:
        if isinstance(ficha, dict) and ficha.get(clave):
            return ficha[clave]
    return None


def a_numero(valor):
    if isinstance(valor, (int, float)):
        return float(valor)
    if isinstance(valor, dict):
        for clave in ("precio", "valor", "eur", "euros", "amount"):
            if clave in valor:
                return a_numero(valor[clave])
        return None
    if isinstance(valor, str):
        limpio = valor.replace("€", "").strip().replace(".", "").replace(",", ".")
        try:
            return float(limpio)
        except ValueError:
            return None
    return None


def precio_de(ficha, estado):
    """Devuelve (precio, aproximado) para 'suelto', 'completo' o 'precintado'."""
    candidatos = []
    precios = ficha.get("precios") if isinstance(ficha, dict) else None
    if isinstance(precios, dict):
        candidatos.append(precios.get(estado))
    candidatos.append(ficha.get(f"precio_{estado}"))
    candidatos.append(ficha.get(estado))
    for candidato in candidatos:
        numero = a_numero(candidato)
        if numero is not None:
            aproximado = bool(ficha.get("aproximado"))
            if isinstance(candidato, dict):
                aproximado = bool(candidato.get("aproximado", aproximado))
            return numero, aproximado
    return None, False


def elegir_ficha(fichas, titulo):
    """Solo vale coincidencia exacta de título normalizado; si no, ninguna."""
    buscado = normalizar(titulo)
    for ficha in fichas:
        if normalizar(campo(ficha, CLAVES_TITULO)) == buscado:
            return ficha
    return None


def estado_precio(juego):
    if juego.get("estado_precio") == "precintado":
        return "precintado"
    if "PRECINTADO" in str(juego.get("estado") or "").upper():
        return "precintado"
    return "completo"


def obtener_ficha(clave, juego):
    """Devuelve (ficha, candidatos) gastando lo mínimo de cuota."""
    url = juego.get("retroindex_url")
    if url:
        fichas = extraer_fichas(pedir(clave, "/ficha", {"url": url}))
        return (fichas[0] if fichas else None), []
    consola = CONSOLAS.get(normalizar(juego.get("plataforma")))
    parametros = {"q": juego["titulo"], "limite": LIMITE_BUSQUEDA}
    if consola:
        parametros["consola"] = consola
    fichas = extraer_fichas(pedir(clave, "/buscar", parametros))
    return elegir_ficha(fichas, juego["titulo"]), fichas


def main():
    clave = os.environ.get("RETROINDEX_API_KEY", "").strip()
    if not clave:
        print("Falta RETROINDEX_API_KEY (en GitHub: Settings > Secrets).")
        return 1
    modo = os.environ.get("RETROINDEX_MODO", "prueba").strip().lower()
    ruta = Path(os.environ.get("JUEGOS_JSON", "data/juegos.json"))
    juegos = json.loads(ruta.read_text(encoding="utf-8"))

    if modo == "prueba":
        juego = juegos[0]
        print(f"Modo prueba con un juego: {juego['titulo']} ({juego.get('plataforma')})")
        ficha, candidatos = obtener_ficha(clave, juego)
        if candidatos:
            print("Ficha tal como la devuelve la API:")
            print(json.dumps(candidatos[0], ensure_ascii=False, indent=2))
        if ficha is None:
            print("Sin coincidencia exacta. Candidatos:",
                  [campo(f, CLAVES_TITULO) for f in candidatos])
            return 0
        estado = estado_precio(juego)
        precio, aproximado = precio_de(ficha, estado)
        print(f"Coincidencia: {campo(ficha, CLAVES_TITULO)} | {campo(ficha, CLAVES_URL)}")
        print(f"Precio {estado}: {precio} € (aproximado: {aproximado})")
        print("Prueba OK, no se ha escrito nada.")
        return 0

    actualizados = sin_coincidencia = sin_precio = 0
    for i, juego in enumerate(juegos):
        if i:
            time.sleep(PAUSA_SEGUNDOS)
        try:
            ficha, candidatos = obtener_ficha(clave, juego)
        except Exception as error:  # red, 429, etc.: se anota y se sigue
            print(f"ERROR {juego['titulo']}: {error}")
            continue
        if ficha is None:
            sin_coincidencia += 1
            print(f"Sin coincidencia exacta: {juego['titulo']} "
                  f"({juego.get('plataforma')}); candidatos: "
                  f"{[campo(f, CLAVES_TITULO) for f in candidatos]}")
            continue
        estado = estado_precio(juego)
        precio, aproximado = precio_de(ficha, estado)
        if precio is None and estado == "precintado":
            precio, aproximado = precio_de(ficha, "completo")
            if precio is not None:
                estado = "completo (sin dato de precintado)"
        if precio is None:
            sin_precio += 1
            print(f"Sin precio publicado: {juego['titulo']}")
            continue
        juego["precio"] = round(precio, 2)
        juego["precio_fuente"] = "Retro Index"
        juego["precio_estado"] = estado
        juego["precio_tipo"] = "estimado" if aproximado else "medido"
        fecha = campo(ficha, CLAVES_FECHA)
        if fecha:
            juego["precio_fecha"] = fecha
        juego["precio_actualizado"] = date.today().isoformat()
        url = campo(ficha, CLAVES_URL)
        if url:
            juego["retroindex_url"] = url
        actualizados += 1

    ruta.write_text(json.dumps(juegos, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    print(f"Actualizados: {actualizados} | sin coincidencia exacta: "
          f"{sin_coincidencia} | sin precio: {sin_precio} | total: {len(juegos)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
