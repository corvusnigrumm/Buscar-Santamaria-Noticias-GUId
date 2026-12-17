import os
import json
import asyncio
import hashlib
import time
import re
import unicodedata
from collections import deque
from core.logger import logger as log
from core.filters import DATA_APP_DIR

CACHE_FILE = os.path.join(DATA_APP_DIR, "ai_tags_cache_v3.json")
_cache = {}

def _cargar_cache():
    global _cache
    if not _cache and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                _cache = json.load(f)
        except Exception as e:
            log.warning(f"[Groq AI] Error leyendo caché de tags: {e}")
            _cache = {}

def _guardar_cache():
    if not _cache:
        return
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning(f"[Groq AI] Error guardando caché de tags: {e}")

def _puntaje(valor) -> int:
    """Convierte lo que devuelva la IA ("85", 85.0, "alto", None) en un entero 0-100."""
    try:
        return max(0, min(100, int(float(valor))))
    except (TypeError, ValueError, OverflowError):
        return 0


def _aplicar_datos_ia(art: dict, datos: dict) -> None:
    """Copia al artículo los campos de la IA con tipos garantizados."""
    tags = datos.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split(",")
    elif not isinstance(tags, list):
        tags = []
    art["tags"] = [str(t).strip() for t in tags if t is not None and str(t).strip()]
    art["trend_score"] = _puntaje(datos.get("trend_score"))
    art["visibility_score"] = _puntaje(datos.get("visibility_score"))
    for campo in ("trend_reason", "seo_angle", "target_audience"):
        art[campo] = str(datos.get(campo) or "")


def _hash_articulo(titulo: str, url: str) -> str:
    clave = f"{titulo.strip().lower()}|{url.strip().lower()}"
    return hashlib.md5(clave.encode("utf-8")).hexdigest()


def _texto_ascii(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", texto).strip()


def _slugify(texto: str, max_palabras: int = 10) -> str:
    tokens = re.findall(r"[a-z0-9]+", _texto_ascii(texto).lower())
    return "-".join(tokens[:max_palabras])


def _recortar(texto: str, max_len: int) -> str:
    texto = re.sub(r"\s+", " ", (texto or "")).strip()
    if len(texto) <= max_len:
        return texto
    return texto[: max_len - 3].rstrip(" ,.;:") + "..."


def _deduplicar_keywords(keywords: list[str]) -> list[str]:
    vistos = set()
    salida = []
    for kw in keywords:
        kw_norm = _texto_ascii(kw).lower()
        if not kw_norm or kw_norm in vistos:
            continue
        vistos.add(kw_norm)
        salida.append(kw.strip())
    return salida


def _keywords_desde_articulo(art: dict) -> list[str]:
    base = []
    categoria = (art.get("categoria") or "").strip().title()
    fuente = (art.get("fuente") or "").strip()
    titulo = art.get("titulo", "")
    tags = art.get("tags", []) or []

    if tags:
        base.extend(tags)

    palabras_titulo = re.findall(r"[A-Za-zÁÉÍÓÚáéíóúÑñ0-9]{4,}", titulo)
    base.extend(palabras_titulo[:4])

    if categoria:
        base.append(categoria)
    if fuente:
        base.append(fuente)

    return _deduplicar_keywords(base)[:6]


def _clasificar_intencion_busqueda(texto_ref: str, categoria: str, keyword_principal: str) -> tuple[str, str]:
    texto = (texto_ref or "").lower()
    categoria_l = (categoria or "").lower()
    keyword_l = (keyword_principal or "").lower()

    patrones_navegacional = (
        "tn", "tn argentina", "revista semana", "infobae", "el colombiano", "el heraldo",
        "forbes", "valora analitik", "la republica",
    )
    patrones_transaccional = (
        "comprar", "precio", "cuanto cuesta", "cotizacion", "cotiza", "solicitar",
        "suscribirse", "descargar", "pagar", "tramitar", "inscribirse",
    )
    patrones_comercial = (
        "mejor", "mejores", "vs", "comparativa", "comparacion", "vale la pena",
        "review", "ranking", "top", "alternativas",
    )
    patrones_informacional = (
        "como", "guia", "que es", "para que sirve", "paso a paso", "consejos",
        "tips", "beneficios", "errores comunes", "claves", "tutorial",
    )

    def contiene(donde, patrones):
        return any(re.search(rf"\b{re.escape(p)}\b", donde) for p in patrones)

    if contiene(texto, patrones_transaccional):
        return "transaccional", "Hay verbos de accion o conversion"
    if contiene(texto, patrones_comercial):
        return "comercial", "Predomina comparacion o evaluacion"
    if contiene(texto, patrones_informacional):
        return "informacional", "Predomina busqueda de explicacion o ayuda"

    if contiene(keyword_l, patrones_navegacional):
        return "navegacional", "La keyword principal parece de marca o medio"
    if contiene(texto, patrones_navegacional):
        return "navegacional", "Se detectan marcas o medios concretos"

    if categoria_l in {"finanzas", "mis finanzas", "economia"} and any(
        p in texto for p in ("subsidio", "credito", "tarjeta", "impuesto", "factura", "devolucion")
    ):
        return "transaccional", "Tema financiero orientado a accion puntual"
    if categoria_l in {"tecnologia", "tendencias", "vida", "salud", "evergreen"}:
        return "informacional", "Categoria asociada a consulta explicativa"

    return "informacional", "Clasificacion por defecto"


def enriquecer_metadatos_seo(articulo: dict) -> dict:
    art = dict(articulo)
    titulo = (art.get("titulo") or "").strip()
    resumen = (art.get("resumen") or "").strip()
    categoria = (art.get("categoria") or "General").strip()
    tags = art.get("tags", []) or []
    trend_score = _puntaje(art.get("trend_score"))

    keywords = _keywords_desde_articulo({**art, "tags": tags})
    keyword_principal = keywords[0] if keywords else categoria.title()

    max_title_len = 68
    suffix = " | Santamaria"
    if len(titulo) + len(suffix) <= max_title_len:
        seo_title = f"{titulo}{suffix}"
    else:
        avail = max_title_len - len(suffix) - 3
        seo_title = f"{titulo[:avail].strip()}...{suffix}" if avail > 0 else titulo[:max_title_len]
    meta_seed = resumen or titulo
    meta_description = _recortar(
        f"{meta_seed} Claves SEO sobre {keyword_principal.lower()} y contexto de {categoria.lower()}.",
        158,
    )

    texto_ref = _texto_ascii(f"{titulo} {resumen} {' '.join(tags)}").lower()
    senales_evergreen = (
        "como", "guia", "consejos", "tips", "que es", "para que sirve",
        "beneficios", "errores comunes", "paso a paso", "claves", "habitos",
    )
    senales_coyuntura = (
        "hoy", "ayer", "ultima hora", "urgente", "en vivo", "esta semana",
        "trm", "dolar", "partido", "elecciones", "accidente",
    )
    evergreen_score = 35
    evergreen_score += min(40, sum(12 for s in senales_evergreen if s in texto_ref))
    evergreen_score -= min(30, sum(10 for s in senales_coyuntura if s in texto_ref))
    evergreen_score += min(15, max(0, 80 - trend_score) // 8)
    evergreen_score = max(0, min(100, evergreen_score))

    if evergreen_score >= 75:
        evergreen_intent = "alto"
        angle = "Guia practica de alto potencial evergreen"
    elif evergreen_score >= 55:
        evergreen_intent = "medio"
        angle = "Enfoque explicativo con oportunidad de actualizar"
    else:
        evergreen_intent = "bajo"
        angle = "Mas cercano a tendencia o coyuntura"

    search_intent, search_intent_reason = _clasificar_intencion_busqueda(
        texto_ref,
        categoria,
        keyword_principal,
    )

    art["focus_keywords"] = keywords
    art["seo_title"] = seo_title
    titulo_slug = titulo
    if "news.google.com" in (art.get("url") or ""):
        titulo_slug = re.sub(r"\s+-\s+[^-]{2,60}$", "", titulo)  # Google añade " - Medio"
    art["seo_slug"] = _slugify(titulo_slug or keyword_principal or categoria)
    art["meta_description"] = meta_description
    art["seo_angle"] = angle
    art["search_intent"] = search_intent
    art["search_intent_reason"] = search_intent_reason
    art["evergreen_score"] = evergreen_score
    art["evergreen_intent"] = evergreen_intent
    return art

class GroqTagService:
    """Servicio que enriquece artículos con tags SEO y scoring de tendencias via Groq AI."""""

    # Cada modelo tiene su propio cupo gratuito en Groq (100 consultas al día), medido el 2026-12-17.
    # Por eso se etiquetan primero las noticias con más valor y no todas.
    PRINCIPAL = {
        "nombre": "gpt-oss-120b",
        "lote": 15,
        "tokens_por_minuto": 8000,   # entrada + salida
        "solo_salida": False,
        "parametros": {
            "model": "openai/gpt-oss-120b",
            "temperature": 0.3,
            "reasoning_effort": "medium",
            "max_completion_tokens": 5500,  # incluye el razonamiento; si se queda corto, corta el JSON
        },
    }
    # Refuerzo: avanza en paralelo con noticias extra y rescata lo que falle en el principal
    REFUERZO = {
        "nombre": "qwen3.8-27b",
        "lote": 6,                   # su límite es de 1.000 tokens de salida por minuto
        "tokens_por_minuto": 1000,
        "solo_salida": True,
        "parametros": {
            "model": "qwen/qwen3.8-27b",
            "temperature": 0.6,
            "top_p": 0.95,
            "reasoning_effort": "none",     # razonar gastaría el cupo de salida
            "max_completion_tokens": 950,   # por encima de 1.000 Groq rechaza el lote
        },
    }
    MAX_ARTICULOS = 90
    MAX_LOTES_RESCATE = 5  # noticias que falló el principal
    MAX_LOTES_EXTRA = 4    # noticias adicionales, mientras el principal trabaja

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.environ.get("GROQ_API_KEY", "")
        self.client = None
        self._disponible = False

        if not self.api_key:
            log.warning("[Groq AI] No se encontró GROQ_API_KEY. Tags deshabilitados.")
            return

        try:
            from groq import AsyncGroq
            self.client = AsyncGroq(api_key=self.api_key, max_retries=4)
            self._disponible = True
            log.info("[Groq AI] Servicio de tags AI inicializado correctamente.")
        except ImportError:
            log.warning("[Groq AI] Paquete 'groq' no instalado. pip install groq")
        except Exception as e:
            log.warning(f"[Groq AI] Error inicializando cliente: {e}")

    @property
    def disponible(self) -> bool:
        return self._disponible

    def _construir_prompt(self, articulos_batch: list[dict]) -> str:
        articulos_texto = []
        for i, art in enumerate(articulos_batch):
            articulos_texto.append(
                f"[{i}] TÍTULO: {art.get('titulo', '')}\n"
                f"    RESUMEN: {art.get('resumen', '')[:200]}\n"
                f"    FUENTE: {art.get('fuente', '')}\n"
                f"    CATEGORÍA: {art.get('categoria', '')}"
            )
        bloque = "\n\n".join(articulos_texto)

        return f"""Eres un analista SEO experto en tendencias de noticias en Colombia y Latinoamérica.
Genera para cada artículo: tags (3-5 keywords SEO relevantes), trend_score (0-100), trend_reason (máximo 15 palabras), seo_angle (máximo 12 palabras), visibility_score (0-100, estimando su potencial de tráfico orgánico o viralidad) y target_audience (1-3 palabras, a quién va dirigido).

ARTÍCULOS:
{bloque}

Responde ÚNICAMENTE con un JSON object válido que contenga un array llamado "resultados".
Formato exacto:
{{
  "resultados": [
    {{"id": 0, "tags": ["tag1", "tag2"], "trend_score": 75, "trend_reason": "Razón breve", "seo_angle": "Guia practica", "visibility_score": 85, "target_audience": "Público General"}}
  ]
}}"""

    async def _llamar_ai(self, prompt: str, modelo: dict) -> tuple[list, int, bool]:
        """Devuelve (resultados, tokens que cuentan para el límite, si conviene dejar de usar el modelo)."""
        try:
            response = await self.client.chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                **modelo["parametros"],
            )
            uso = response.usage
            tokens = (uso.completion_tokens if modelo["solo_salida"] else uso.total_tokens) if uso else 0
            data = json.loads(response.choices[0].message.content or "")
            resultados = data.get("resultados") if isinstance(data, dict) else None
            return (resultados if isinstance(resultados, list) else []), tokens, False
        except json.JSONDecodeError as e:
            log.warning(f"[Groq AI] {modelo['nombre']}: respuesta no es JSON válido: {e}")
            return [], modelo["tokens_por_minuto"], False
        except Exception as e:
            log.warning(f"[Groq AI] {modelo['nombre']}: error en llamada API: {e}")
            # Límite agotado tras los reintentos, o clave inválida: seguir no serviría
            return [], 0, getattr(e, "status_code", None) in (401, 403, 429)

    async def _etiquetar_lote(self, lote: list[dict], modelo: dict) -> tuple[list[dict], float, bool]:
        """Etiqueta un lote. Devuelve (noticias sin etiquetar, segundos a esperar, modelo agotado)."""
        inicio = time.monotonic()
        resultados, tokens, agotado = await self._llamar_ai(self._construir_prompt(lote), modelo)
        listos = set()
        for item in resultados:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get("id", -1))
            except (TypeError, ValueError):
                continue
            if not 0 <= idx < len(lote):
                continue
            art = lote[idx]
            _aplicar_datos_ia(art, item)
            if not art["tags"]:
                continue
            art.update(enriquecer_metadatos_seo(art))
            listos.add(idx)
            _cache[_hash_articulo(art.get("titulo", ""), art.get("url", ""))] = {
                campo: art[campo] for campo in (
                    "tags", "trend_score", "trend_reason", "seo_angle", "visibility_score", "target_audience",
                )
            }
        espera = tokens * 60 / modelo["tokens_por_minuto"] - (time.monotonic() - inicio)
        return [a for i, a in enumerate(lote) if i not in listos], max(0.0, espera), agotado

    async def generar_tags_batch(self, articulos: list[dict], callback=None) -> list[dict]:
        if not self._disponible:
            log.info("[Groq AI] Servicio no disponible. Retornando artículos sin tags.")
            return articulos

        _cargar_cache()

        total = len(articulos)
        procesados = 0
        sin_cache = []

        for art in articulos:
            h = _hash_articulo(art.get("titulo", ""), art.get("url", ""))
            if h in _cache:
                cached = _cache[h]
                _aplicar_datos_ia(art, cached)
                art.update(enriquecer_metadatos_seo(art))
                procesados += 1
            else:
                sin_cache.append(art)

        # Primero las oportunidades: exclusivas y con más medios cubriéndolas
        orden = {"ALTA": 0, "MEDIA": 1}
        sin_cache.sort(key=lambda a: (
            orden.get(a.get("exclusividad"), 2) == 2,
            -len(a.get("medios", ())),
            orden.get(a.get("exclusividad"), 2),
        ))
        extras = deque(sin_cache[self.MAX_ARTICULOS:])
        sin_cache = sin_cache[:self.MAX_ARTICULOS]

        if sin_cache:
            log.info(f"[Groq AI] {procesados}/{total} desde caché. Procesando {len(sin_cache)} artículos nuevos...")
        else:
            log.info(f"[Groq AI] {total}/{total} artículos ya en caché. Sin llamadas API.")
            return articulos

        por_rescatar = deque()
        principal_termino = asyncio.Event()
        conteo = {self.PRINCIPAL["nombre"]: 0, self.REFUERZO["nombre"]: 0}

        def anotar(modelo, cantidad):
            conteo[modelo["nombre"]] += cantidad
            hechos = procesados + sum(conteo.values())
            log.info(f"[Groq AI] {modelo['nombre']}: +{cantidad}. Etiquetadas: {hechos}/{total}.")
            if callback:
                callback(hechos, total)

        async def trabajar_principal():
            modelo = self.PRINCIPAL
            try:
                for inicio in range(0, len(sin_cache), modelo["lote"]):
                    lote = sin_cache[inicio:inicio + modelo["lote"]]
                    faltantes, espera, agotado = await self._etiquetar_lote(lote, modelo)
                    por_rescatar.extend(faltantes)
                    anotar(modelo, len(lote) - len(faltantes))
                    siguiente = inicio + modelo["lote"]
                    if agotado:
                        por_rescatar.extend(sin_cache[siguiente:])
                        log.warning(f"[Groq AI] {modelo['nombre']} sin cupo o rechazado: sigue el refuerzo.")
                        break
                    if siguiente < len(sin_cache):
                        await asyncio.sleep(espera)
            finally:
                principal_termino.set()

        async def trabajar_refuerzo():
            modelo = self.REFUERZO
            rescates = lotes_extra = 0
            while rescates < self.MAX_LOTES_RESCATE:
                # Lo fallido va primero; las extra solo mientras el principal siga, para no alargar la búsqueda
                puede_extra = not principal_termino.is_set() and lotes_extra < self.MAX_LOTES_EXTRA
                origen = por_rescatar or (extras if puede_extra else None)
                if not origen:
                    if principal_termino.is_set():
                        break
                    await asyncio.sleep(0.5)
                    continue
                if origen is por_rescatar:
                    rescates += 1
                else:
                    lotes_extra += 1
                lote = [origen.popleft() for _ in range(min(modelo["lote"], len(origen)))]
                faltantes, espera, agotado = await self._etiquetar_lote(lote, modelo)
                anotar(modelo, len(lote) - len(faltantes))
                if agotado:
                    log.warning(f"[Groq AI] {modelo['nombre']} sin cupo o rechazado: se detiene el refuerzo.")
                    break
                limite = time.monotonic() + espera
                try:
                    await asyncio.wait_for(principal_termino.wait(), espera)
                except asyncio.TimeoutError:
                    continue
                if not por_rescatar:
                    break
                await asyncio.sleep(max(0.0, limite - time.monotonic()))

        await asyncio.gather(trabajar_principal(), trabajar_refuerzo())

        _guardar_cache()
        log.info(f"[Groq AI] ✓ Enriquecimiento completado: {procesados + sum(conteo.values())} de {total} "
                 f"({', '.join(f'{k}: {v}' for k, v in conteo.items())}).")
        return articulos
