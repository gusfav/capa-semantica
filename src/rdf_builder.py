"""
rdf_builder.py

Este modulo construye el grafo de negocio PURO desde el documento Word.

Cambio conceptual:
- Ya NO intenta mapear conceptos directamente a tablas o columnas.
- Primero extrae terminos de negocio.
- Luego propone cual es el concepto estandar/canonico.
- Guarda un JSON editable para que el usuario confirme o corrija la estandarizacion.
- Genera business_graph.ttl solo con relaciones de negocio:
    termino -> synonymOf -> concepto estandar

Despues, en otra etapa, otro modulo propone mappings tecnicos
solo para los conceptos estandar aprobados.

Chunking:
- El Word se divide en secciones por heading.
- Cada seccion se parte en chunks de MAX_CHUNK_CHARS con solapamiento de OVERLAP_CHARS.
- Cada chunk se envia al LLM con un header: archivo, titulo, subtitulo.
- Los resultados de todos los chunks se fusionan y deduplicam por standard_label.
"""

import json
import logging
import re
from pathlib import Path

from docx import Document
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

logger = logging.getLogger(__name__)

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

DOC_PATH = BASE_DIR / "docs" / "business_glossary.docx"

# Grafo de negocio puro, sin mappings tecnicos.
BUSINESS_GRAPH_PATH = BASE_DIR / "semantic" / "business_graph.ttl"

# Archivo editable por el usuario desde Streamlit.
STANDARD_REVIEW_PATH = BASE_DIR / "semantic" / "business_terms_review.json"


MAX_CHUNK_CHARS = 5000
OVERLAP_CHARS = 500


def get_llm():
    """
    Devuelve el LLM usado para extraer terminos de negocio desde el Word.
    """
    return ChatOpenAI(model="gpt-4o-mini", temperature=0)


# ---------------------------------------------------------------------------
# Chunking del documento Word
# ---------------------------------------------------------------------------

def parse_docx_sections(doc_path: Path) -> list[dict]:
    """
    Lee el .docx y devuelve una lista de secciones.

    Cada seccion tiene:
    - title    : texto del ultimo Heading 1 visto (vacio si no hay ninguno)
    - subtitle : texto del ultimo Heading 2/3 visto (vacio si no hay ninguno)
    - paragraphs: lista de strings con el contenido de la seccion

    Cuando aparece un Heading 1 nuevo se abre una seccion nueva.
    Cuando aparece un Heading 2/3 se actualiza el subtitulo pero
    NO se abre una seccion nueva (los parrafos siguen acumulandose
    bajo el mismo titulo principal).
    """
    doc = Document(str(doc_path))

    sections = []
    current = {"title": "", "subtitle": "", "paragraphs": []}

    for para in doc.paragraphs:
        text = para.text.strip()

        if not text:
            continue

        style = para.style.name if para.style else ""

        if style.startswith("Heading 1"):
            # Guardar seccion anterior si tiene contenido
            if current["paragraphs"]:
                sections.append(current)
            current = {"title": text, "subtitle": "", "paragraphs": []}

        elif style.startswith("Heading 2") or style.startswith("Heading 3"):
            current["subtitle"] = text

        else:
            current["paragraphs"].append(text)

    # Guardar la ultima seccion
    if current["paragraphs"]:
        sections.append(current)

    # Si el documento no tenia headings, devolvemos una unica seccion
    if not sections:
        all_text = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        sections = [{"title": "", "subtitle": "", "paragraphs": all_text}]

    return sections


def chunk_section(section: dict, max_chars: int, overlap: int) -> list[dict]:
    """
    Divide una seccion en chunks de hasta max_chars caracteres.

    Si el texto total de la seccion cabe en un solo chunk, devuelve uno.
    Si no, parte el texto acumulando parrafos hasta llegar al limite,
    luego solapa los ultimos `overlap` caracteres con el siguiente chunk.

    Cada chunk hereda title y subtitle de la seccion.
    """
    title = section["title"]
    subtitle = section["subtitle"]
    paragraphs = section["paragraphs"]

    # Unir parrafos con salto de linea
    full_text = "\n".join(paragraphs)

    if len(full_text) <= max_chars:
        return [{"title": title, "subtitle": subtitle, "text": full_text}]

    chunks = []
    start = 0

    while start < len(full_text):
        end = start + max_chars
        chunk_text = full_text[start:end]
        chunks.append({"title": title, "subtitle": subtitle, "text": chunk_text})

        if end >= len(full_text):
            break

        # Avanzar restando el solapamiento
        start = end - overlap

    return chunks


def build_chunks(doc_path: Path) -> list[dict]:
    """
    Parsea el documento y genera todos los chunks listos para enviar al LLM.

    Cada chunk tiene:
    - filename : nombre del archivo
    - title    : titulo de la seccion
    - subtitle : subtitulo de la seccion
    - text     : contenido de hasta MAX_CHUNK_CHARS caracteres
    """
    filename = doc_path.name
    sections = parse_docx_sections(doc_path)

    chunks = []

    for section in sections:
        for chunk in chunk_section(section, MAX_CHUNK_CHARS, OVERLAP_CHARS):
            chunks.append({
                "filename": filename,
                "title": chunk["title"],
                "subtitle": chunk["subtitle"],
                "text": chunk["text"],
            })

    return chunks


def format_chunk_for_prompt(chunk: dict) -> str:
    """
    Arma el texto que se envia al LLM para un chunk.

    Incluye un header con: archivo, titulo, subtitulo.
    Luego el contenido del chunk.
    """
    lines = []
    lines.append(f"Archivo: {chunk['filename']}")

    if chunk["title"]:
        lines.append(f"Seccion: {chunk['title']}")

    if chunk["subtitle"]:
        lines.append(f"Subseccion: {chunk['subtitle']}")

    lines.append("---")
    lines.append(chunk["text"])

    return "\n".join(lines)


def merge_extracted_terms(all_terms: list[list[dict]]) -> list[dict]:
    """
    Fusiona y deduplica terminos extraidos de multiples chunks.

    Criterio de deduplicacion: term_label (normalizado a minusculas).

    Cada termino del documento es una entrada independiente con su propia definicion.
    Multiples terminos pueden compartir el mismo standard_label (ej: "cliente residencial"
    y "cliente activo" ambos apuntan a standard_label="cliente") — eso es correcto y
    deseado: el grafo tendra un StandardBusinessConcept "cliente" con dos BusinessTerm
    distintos apuntandole via synonymOf, cada uno con su propia definicion.

    Si el mismo term_label aparece en multiples chunks, se queda con la definicion
    mas larga (mas completa) y se acumulan los sinonimos.
    """
    seen: dict[str, dict] = {}

    for terms in all_terms:
        for term in terms:
            # Clave de deduplicacion: term_label normalizado
            key = term.get("term_label", "").strip().lower()

            if not key:
                continue

            if key not in seen:
                seen[key] = dict(term)
                seen[key]["_synonyms_set"] = set(term.get("synonyms", []))
            else:
                existing = seen[key]

                # Mismo termino en chunks distintos: quedarse con la definicion mas larga
                existing_def = existing.get("definition", "").strip()
                new_def = term.get("definition", "").strip()
                if len(new_def) > len(existing_def):
                    existing["definition"] = new_def

                # Acumular sinonimos sin duplicados
                existing["_synonyms_set"].update(term.get("synonyms", []))

    # Materializar el set de sinonimos y limpiar clave interna
    result = []
    for item in seen.values():
        item["synonyms"] = sorted(item.pop("_synonyms_set"))
        result.append(item)

    return result


def slugify(text: str) -> str:
    """
    Convierte un texto en un identificador simple para RDF.

    Ejemplo:
    "Deuda vencida" -> "DeudaVencida"
    """
    text = text.strip().lower()

    text = text.replace("á", "a").replace("é", "e").replace("í", "i")
    text = text.replace("ó", "o").replace("ú", "u").replace("ñ", "n")

    words = re.findall(r"[a-zA-Z0-9]+", text)

    return "".join(word.capitalize() for word in words)


def ttl_literal(value):
    """
    Escapa strings para que sean seguros dentro de Turtle.
    """
    if value is None:
        return ""

    value = str(value)
    value = value.replace("\\", "\\\\")
    value = value.replace('"', '\\"')
    value = value.replace("\n", " ")

    return value


def load_standard_review():
    """
    Carga el archivo editable de revision de terminos.

    Si todavia no existe, devuelve una lista vacia.
    """
    if not STANDARD_REVIEW_PATH.exists():
        return []

    return json.loads(
        STANDARD_REVIEW_PATH.read_text(encoding="utf-8")
    )


def save_standard_review(items: list[dict]):
    """
    Guarda la revision de terminos editada por el usuario.
    """
    STANDARD_REVIEW_PATH.parent.mkdir(exist_ok=True)

    STANDARD_REVIEW_PATH.write_text(
        json.dumps(items, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


def extract_business_terms_from_document(document_text: str, table_names: list[str] | None = None):
    """
    Usa el LLM para extraer terminos de negocio desde un fragmento de documento.

    document_text ya viene formateado con header (archivo, seccion, subseccion)
    generado por format_chunk_for_prompt().

    table_names: nombres de tablas existentes en el DWH. Cuando se proveen, el LLM
    los usa como ancla para identificar el sustantivo canonico — evita proponer
    "cliente residencial" como estandar cuando "customers" (cliente) ya existe en el DWH.
    """
    # Bloque de contexto tecnico opcional.
    if table_names:
        dwh_context = (
            "Entidades canonicas conocidas del DWH (nombres de tablas):\n"
            + "\n".join(f"- {t}" for t in table_names)
            + "\n\n"
            "Usa estas entidades como ancla para identificar el sustantivo canonico. "
            "Si el documento menciona una variante calificada de una entidad que ya "
            "existe en el DWH (ej: 'cliente residencial' cuando existe 'customers'), "
            "el standard_label debe ser el sustantivo canonico que representa esa entidad "
            "(ej: 'cliente'), y la variante calificada queda como sinonimo."
        )
    else:
        dwh_context = ""

    prompt = f"""
Sos un experto en data governance, glosarios de negocio y capas semanticas.

A partir del siguiente fragmento de documento de negocio, extrae UNA ENTRADA POR TERMINO
que aparezca definido en el documento. Cada termino calificado (ej: "cliente activo",
"cliente residencial") debe ser una entrada propia, con su propia definicion.

MUY IMPORTANTE — UNA ENTRADA POR TERMINO DEL DOCUMENTO:
- Si el documento define "cliente residencial" y "cliente activo" por separado,
  devolve DOS entradas, una para cada uno.
- Cada entrada tiene su propia definicion preservada del documento.
- Todas las variantes del mismo sustantivo canonico comparten el mismo standard_label.
- NO colapses todos los terminos de un mismo sustantivo en una sola entrada.

MUY IMPORTANTE — SEPARACION DE SUSTANTIVOS Y ATRIBUTOS:
- El standard_label debe ser el SUSTANTIVO CANONICO de negocio, sin adjetivos.
- Los calificadores (activo, residencial, vencida, etc.) van en el term_label y en los synonyms,
  pero el standard_label es el sustantivo limpio.
- Ejemplos:
    "cliente activo"      -> term_label="cliente activo",      standard_label="cliente"
    "cliente residencial" -> term_label="cliente residencial",  standard_label="cliente"
    "deuda vencida"       -> term_label="deuda vencida",        standard_label="deuda"
- is_standard_candidate=true SOLO para el termino que representa el sustantivo puro
  (ej: "cliente", "deuda"). Si el documento no define el sustantivo puro de forma explicita,
  marcalo en el termino mas generico.
- Excepcion: entidades compuestas indivisibles (ej: "orden de compra") pueden ser estandar.

MUY IMPORTANTE — DEFINICION:
- Cada termino lleva la definicion EXACTA que le corresponde segun el documento.
- Preservar todas las condiciones: restricciones, exclusiones, criterios de alcance, estados.
- No traducir condiciones a SQL. No usar nombres fisicos de tablas, columnas o valores.

{dwh_context}

Devolve exclusivamente JSON valido, sin markdown, con esta estructura:

[
  {{
    "term_id": "ClienteResidencial",
    "term_label": "cliente residencial",
    "definition": "Aquel que pertenece al segmento de clientes orientado al uso domestico o del hogar.",
    "is_standard_candidate": false,
    "standard_label": "cliente",
    "synonyms": ["cliente hogar"],
    "rationale": "Variante calificada de cliente. El calificador residencial es un atributo de segmento."
  }},
  {{
    "term_id": "ClienteActivo",
    "term_label": "cliente activo",
    "definition": "Aquel que mantiene una relacion comercial vigente y habilitada con la compania.",
    "is_standard_candidate": false,
    "standard_label": "cliente",
    "synonyms": ["cliente vigente", "cliente habilitado"],
    "rationale": "Variante calificada de cliente. El calificador activo indica estado operativo."
  }}
]

Reglas:
- term_id en PascalCase del term_label (no del standard_label).
- term_label: el termino tal como aparece en el documento.
- is_standard_candidate=true solo si el termino ES el sustantivo canonico puro.
- standard_label: sustantivo limpio compartido por todas las variantes del mismo concepto.
- synonyms: otras formas de mencionar ESE MISMO termino calificado (no las variantes del estandar).
- No inventes conceptos no soportados por el documento.
- Si no hay terminos relevantes, devuelve [].
- Devolve solo JSON valido.

Fragmento de documento:
{document_text}
"""

    llm = get_llm()
    response = llm.invoke(prompt)

    raw = response.content.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()

    return json.loads(raw)


def normalize_review_items(extracted_terms: list[dict], source_file: str | None = None):
    """
    Normaliza la salida del LLM a una estructura editable por la app.

    Campos editables por el usuario:
    - is_standard
    - standard_label
    - review_status

    source_file: nombre del archivo de origen (opcional, para trazabilidad).
    """
    import datetime
    normalized = []

    for item in extracted_terms:
        term_label = item.get("term_label", "").strip()
        standard_label = item.get("standard_label", "").strip() or term_label

        entry = {
            "term_id": item.get("term_id") or slugify(term_label),
            "term_label": term_label,
            "definition": item.get("definition", ""),
            "is_standard": bool(item.get("is_standard_candidate", False)),
            "standard_label": standard_label,
            "synonyms": item.get("synonyms", []),
            "rationale": item.get("rationale", ""),
            # candidate = propuesto por IA, approved = validado por usuario
            "review_status": "candidate",
            "extracted_at": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if source_file:
            entry["source_file"] = source_file

        normalized.append(entry)

    return normalized


def get_approved_standard_concepts():
    """
    Devuelve un concepto por standard_label unico, con todas las definiciones
    de sus terminos consolidadas.

    La etapa de mappings tecnicos recibe esta lista para derivar reglas SQL.
    Consolida las definiciones de todos los terminos que apuntan al mismo
    standard_label, separadas por ' / ', para que el LLM de mapping pueda
    ver todas las condiciones (ej: "residencial" y "activo") juntas.
    """
    items = load_standard_review()

    # Agrupar por standard_label: acumular definiciones de todos los terminos
    unique: dict[str, dict] = {}

    for item in items:
        std_label = item.get("standard_label", "").strip()
        if not std_label:
            continue

        concept_id = slugify(std_label)
        item_def   = item.get("definition", "").strip()

        if concept_id not in unique:
            unique[concept_id] = {
                "concept_id": concept_id,
                "label":      std_label,
                "definition": item_def,
            }
        else:
            existing_def = unique[concept_id]["definition"]
            # Concatenar definiciones distintas para que el LLM vea todas las condiciones
            if item_def and item_def != existing_def:
                unique[concept_id]["definition"] = existing_def + " / " + item_def

    return list(unique.values())


def review_items_to_business_turtle(items: list[dict]):
    """
    Convierte la revision de terminos a Turtle.

    Este grafo sigue siendo SOLO de negocio:
    - crea nodos StandardBusinessConcept para terminos estandar
    - crea nodos BusinessTerm para sinonimos o variantes
    - conecta terminos no estandar con synonymOf
    """
    turtle = """
@prefix ex: <http://example.com/semantic-layer#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""

    # Primero creamos los conceptos estandar unicos.
    # La definicion del StandardBusinessConcept se toma del item con is_standard=true.
    # Si no hay ninguno marcado como estandar, se usa la definicion mas larga
    # entre los items que apuntan a ese standard_label.
    standards = {}

    for item in items:
        standard_label = item.get("standard_label", "").strip()

        if not standard_label:
            continue

        standard_id = slugify(standard_label)
        item_def    = item.get("definition", "").strip()
        is_std      = item.get("is_standard", False)

        if standard_id not in standards:
            standards[standard_id] = {
                "label":      standard_label,
                "definition": item_def,
                "has_explicit_standard": is_std,
            }
        else:
            existing = standards[standard_id]
            if is_std and not existing["has_explicit_standard"]:
                # Este item es el estandar canonico: su definicion tiene prioridad
                existing["definition"] = item_def
                existing["has_explicit_standard"] = True
            elif not existing["has_explicit_standard"] and len(item_def) > len(existing["definition"]):
                # Sin estandar explicito aun: usar la definicion mas larga
                existing["definition"] = item_def

    for standard_id, standard in standards.items():
        turtle += f"ex:{standard_id} a ex:StandardBusinessConcept ;\n"
        turtle += f'  rdfs:label "{ttl_literal(standard["label"])}" ;\n'
        turtle += f'  ex:businessDefinition "{ttl_literal(standard["definition"])}" .\n\n'

    # Despues creamos los terminos de negocio y sus relaciones.
    for item in items:
        term_label = item.get("term_label", "").strip()
        standard_label = item.get("standard_label", "").strip()

        if not term_label or not standard_label:
            continue

        term_id = item.get("term_id") or slugify(term_label)
        standard_id = slugify(standard_label)

        turtle += f"ex:{term_id} a ex:BusinessTerm ;\n"
        turtle += f'  rdfs:label "{ttl_literal(term_label)}" ;\n'
        turtle += f'  ex:businessDefinition "{ttl_literal(item.get("definition", ""))}" ;\n'
        turtle += f'  ex:isStandard "{str(item.get("is_standard", False)).lower()}" ;\n'
        turtle += f'  ex:standardLabel "{ttl_literal(standard_label)}" ;\n'
        turtle += f'  ex:reviewStatus "{ttl_literal(item.get("review_status", "candidate"))}" ;\n'
        turtle += f'  ex:inferenceRationale "{ttl_literal(item.get("rationale", ""))}"'

        # Si el termino no es estandar, lo conectamos al estandar.
        if term_label.lower() != standard_label.lower():
            turtle += f" ;\n  ex:synonymOf ex:{standard_id}"

        turtle += " .\n\n"

        # Tambien cargamos los sinonimos explicitamente mencionados.
        for synonym in item.get("synonyms", []):
            synonym_id = slugify(synonym)

            turtle += f"ex:{synonym_id} a ex:BusinessTerm ;\n"
            turtle += f'  rdfs:label "{ttl_literal(synonym)}" ;\n'
            turtle += f'  ex:isStandard "false" ;\n'
            turtle += f'  ex:standardLabel "{ttl_literal(standard_label)}" ;\n'
            turtle += f"  ex:synonymOf ex:{standard_id} .\n\n"

    return turtle


def _ingest_turtle_to_store(turtle: str, label: str) -> dict:
    """
    Limpia los nodos de negocio existentes y reingiere el Turtle en el GraphStore.

    Antes de ingerir, elimina los nodos :StandardBusinessConcept y :BusinessTerm
    para que una nueva corrida no acumule conceptos viejos que ya no existen
    en el documento.

    Args:
        turtle: contenido Turtle a ingerir.
        label:  nombre legible del grafo (para logs).

    Retorna el IngestReport.
    """
    from src.graph_store import get_graph_store
    gs = get_graph_store()

    # Limpiar nodos de negocio antes de reingerir para evitar acumulacion
    removed_concepts = gs.remove_nodes_by_label("StandardBusinessConcept")
    removed_terms    = gs.remove_nodes_by_label("BusinessTerm")
    logger.info(
        "[rdf-builder] limpieza previa a ingest — "
        "StandardBusinessConcept: %d, BusinessTerm: %d eliminados",
        removed_concepts, removed_terms,
    )

    report = gs.ingest_turtle(turtle)
    logger.info(
        "[rdf-builder] %s ingerido en graph store — ingested=%d  skipped=%d",
        label, report["ingested"], report["skipped"],
    )
    return report


def build_business_graph_from_review():
    """
    Regenera business_graph.ttl desde el archivo editable de revision.

    Esto se usa despues de que el usuario cambia is_standard o standard_label.
    Tambien reingiere el grafo actualizado en el GraphStore.
    """
    items = load_standard_review()
    turtle = review_items_to_business_turtle(items)

    BUSINESS_GRAPH_PATH.parent.mkdir(exist_ok=True)
    BUSINESS_GRAPH_PATH.write_text(turtle, encoding="utf-8")

    ingest_report = _ingest_turtle_to_store(turtle, "business_graph (from review)")

    return items, turtle, ingest_report


def build_business_graph_from_docx(doc_path=None):
    """
    Funcion principal llamada desde Streamlit.

    Flujo con chunking:
    1. Parsea el Word en secciones por heading.
    2. Divide secciones largas en chunks de MAX_CHUNK_CHARS con solapamiento OVERLAP_CHARS.
    3. Por cada chunk: arma header (archivo/seccion/subseccion) + llama al LLM.
    4. Fusiona y deduplica los terminos de todos los chunks.
    5. Normaliza, guarda business_terms_review.json y genera business_graph.ttl.
    6. Ingiere el grafo en el GraphStore (Oxigraph).

    doc_path: Path o string opcional. Si no se pasa, usa DOC_PATH por defecto.

    Retorna:
        review_items  : lista de terminos normalizados
        turtle        : string con el grafo en formato Turtle
        doc_stats     : dict con metricas del documento procesado
        ingest_report : IngestReport del GraphStore
    """
    resolved_path = Path(doc_path) if doc_path else DOC_PATH

    if not resolved_path.exists():
        raise FileNotFoundError(f"No encontre el documento en: {resolved_path}")

    sections = parse_docx_sections(resolved_path)
    chunks = []

    for section in sections:
        for chunk in chunk_section(section, MAX_CHUNK_CHARS, OVERLAP_CHARS):
            chunks.append({
                "filename": resolved_path.name,
                "title": chunk["title"],
                "subtitle": chunk["subtitle"],
                "text": chunk["text"],
            })

    # Obtener nombres de tablas del DWH como ancla para el LLM.
    # Si DuckDB no esta disponible, seguimos sin ese contexto.
    try:
        from src.db import get_schema_metadata
        table_names = [t["table"] for t in get_schema_metadata()]
    except Exception:
        table_names = None

    all_extracted = []

    for chunk in chunks:
        formatted = format_chunk_for_prompt(chunk)
        terms = extract_business_terms_from_document(formatted, table_names=table_names)
        all_extracted.append(terms)

    merged_terms = merge_extracted_terms(all_extracted)
    new_items = normalize_review_items(merged_terms, source_file=resolved_path.name)

    # Mergear incrementalmente con los terminos ya existentes.
    # Los terminos del docx nuevo reemplazan los existentes con el mismo term_id
    # solo si el usuario no los habia aprobado (review_status != "approved").
    existing_items = load_standard_review()
    existing_by_id = {item["term_id"]: item for item in existing_items}

    for new_item in new_items:
        tid = new_item["term_id"]
        if tid in existing_by_id and existing_by_id[tid].get("review_status") == "approved":
            # Preservar el termino aprobado por el usuario — no sobreescribir
            pass
        else:
            existing_by_id[tid] = new_item

    review_items = list(existing_by_id.values())
    save_standard_review(review_items)

    turtle = review_items_to_business_turtle(review_items)

    BUSINESS_GRAPH_PATH.parent.mkdir(exist_ok=True)
    BUSINESS_GRAPH_PATH.write_text(turtle, encoding="utf-8")

    # Ingerir en el GraphStore.
    ingest_report = _ingest_turtle_to_store(turtle, "business_graph (from docx)")

    # Calcular metricas del documento.
    unique_titles  = len({s["title"] for s in sections if s["title"]})
    total_synonyms = sum(len(item.get("synonyms", [])) for item in review_items)
    standard_count = sum(1 for item in review_items if item.get("is_standard"))

    doc_stats = {
        "titulos":            unique_titles,
        "secciones":          len(sections),
        "chunks":             len(chunks),
        "terminos_extraidos": len(review_items),
        "conceptos_estandar": standard_count,
        "sinonimos":          total_synonyms,
    }

    return review_items, turtle, doc_stats, ingest_report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    review_items, turtle, doc_stats, ingest_report = build_business_graph_from_docx()

    print("Metricas del documento:")
    print(json.dumps(doc_stats, indent=2, ensure_ascii=False))

    print("\nIngest report (primeros 5 triples):")
    for t in ingest_report["triples"][:5]:
        print(f"  [{t['status']}] {t['subject']} | {t['rationale']}")

    print("\nTerminos de negocio propuestos:")
    print(json.dumps(review_items, indent=2, ensure_ascii=False))

    print("\nBusiness graph:")
    print(turtle)