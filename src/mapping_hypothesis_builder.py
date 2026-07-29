"""
mapping_hypothesis_builder.py

Este modulo propone mappings tecnicos SOLO para conceptos estandar.

Entrada:
- business_terms_review.json
- metadata tecnica desde get_schema_metadata()

Salida:
- semantic/mapping_hypotheses.json
- semantic/published_semantic_graph.ttl, cuando el usuario aprueba mappings

Regla de gobierno:
El LLM propone.
El usuario aprueba, edita o rechaza.
Solo lo aprobado pasa al grafo publicado.
"""

import json
import logging
import re
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from src.db import get_schema_metadata
from src.graph_store import get_graph_store

logger = logging.getLogger(__name__)
from src.rdf_builder import (
    get_approved_standard_concepts,
    load_standard_review,
    review_items_to_business_turtle,
    slugify,
    ttl_literal
)
from src.rdf_utils import table_resource, column_resource

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

MAPPING_HYPOTHESES_PATH = BASE_DIR / "semantic" / "mapping_hypotheses.json"
PUBLISHED_GRAPH_PATH = BASE_DIR / "semantic" / "published_semantic_graph.ttl"


def get_llm():
    """
    LLM usado para proponer mappings tecnicos candidatos.
    """
    return ChatOpenAI(model="gpt-4o-mini", temperature=0)


def load_mapping_hypotheses():
    """
    Carga mappings candidatos si existen.
    """
    if not MAPPING_HYPOTHESES_PATH.exists():
        return []

    return json.loads(
        MAPPING_HYPOTHESES_PATH.read_text(encoding="utf-8")
    )


def save_mapping_hypotheses(items: list[dict]):
    """
    Guarda mappings candidatos editables por el usuario.
    """
    MAPPING_HYPOTHESES_PATH.parent.mkdir(exist_ok=True)

    MAPPING_HYPOTHESES_PATH.write_text(
        json.dumps(items, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


def format_schema_for_mapping(schema_metadata: list[dict]):
    """
    Convierte la metadata tecnica en texto compacto para el LLM.

    Incluye:
    - tablas
    - columnas
    - tipos
    - comentarios tecnicos si existen
    - ejemplos de valores si existen
    """
    text = ""

    for table in schema_metadata:
        text += f"\nTabla: {table['table']}\n"

        if table.get("table_comment"):
            text += f"Comentario: {table['table_comment']}\n"

        for column in table.get("columns", []):
            # Soporta metadata nueva en formato dict.
            if isinstance(column, dict):
                column_name = column.get("name", "")
                data_type = column.get("data_type", "")
                comment = column.get("comment", "")
                samples = column.get("sample_values", [])
                distinct_count = column.get("distinct_count")

                text += f"- {column_name}: {data_type}"

                if comment:
                    text += f" | Comentario: {comment}"

                if distinct_count is not None:
                    text += f" | Distinct: {distinct_count}"

                if samples:
                    # json.dumps garantiza true/false minusculas para booleanos
                    text += f" | Valores ejemplo: {json.dumps(samples, ensure_ascii=False)}"

                text += "\n"

            # Soporta metadata vieja en formato tupla: (column_name, data_type).
            else:
                column_name, data_type = column
                text += f"- {column_name}: {data_type}\n"

    return text


def normalize_mapping_items(raw_items: list[dict]):
    """
    Normaliza la respuesta del LLM.

    Campos editables por el usuario:
    - table
    - columns
    - value
    - sql_rule
    - mapping_status
    """
    normalized = []

    for item in raw_items:
        concept_label = item.get("concept_label", "")
        table = item.get("table", "")
        columns = item.get("columns", [])

        if isinstance(columns, str):
            columns = [columns]

        normalized.append({
            "mapping_id": item.get("mapping_id") or slugify(
                concept_label + "_" + table + "_" + "_".join(columns)
            ),
            "concept_label": concept_label,
            "table": table,
            "columns": columns,
            "value": item.get("value", ""),
            "sql_rule": item.get("sql_rule", ""),
            "confidence": item.get("confidence", "medium"),
            "rationale": item.get("rationale", ""),
            # candidate = propuesto por IA
            # approved = validado por usuario
            # rejected = descartado por usuario
            "mapping_status": "candidate"
        })

    return normalized


def generate_mapping_hypotheses():
    """
    Genera mappings candidatos SOLO para conceptos estandar aprobados.

    Flujo:
    1. Lee conceptos estandar.
    2. Lee metadata tecnica.
    3. Pide al LLM hipotesis de mapping.
    4. Guarda mapping_hypotheses.json.
    """
    standard_concepts = get_approved_standard_concepts()
    schema_metadata = get_schema_metadata()
    schema_text = format_schema_for_mapping(schema_metadata)

    prompt = f"""
Sos un experto en data governance, semantic layer y modelado de datos.

Tu tarea es proponer hipotesis de mapping tecnico entre conceptos de negocio ESTANDAR
y metadata tecnica disponible.

MUY IMPORTANTE — REGLAS GENERALES:
- Solo mapear conceptos estandar.
- No mapear sinonimos.
- Si un concepto no tiene evidencia tecnica, no inventes mapping.
- La regla SQL debe ser condicion tipo WHERE, sin SELECT, sin FROM.
- Usa solo tablas, columnas y valores observados en la metadata tecnica.
- Devolve exclusivamente JSON valido, sin markdown.

MUY IMPORTANTE — TRADUCCION DE DEFINICIONES A SQL:
- Lee con atencion la "definition" de cada concepto estandar.
- Si la definicion menciona condiciones de estado, traduce a filtro SQL usando los valores observados en la metadata.
  Ejemplo: "permanecen impagas" -> status = 'UNPAID'
- Si la definicion menciona condiciones temporales, traduce a filtro SQL usando CURRENT_DATE.
  Ejemplo: "cuya fecha de vencimiento ya fue superada" -> due_date < CURRENT_DATE
- Si la definicion menciona exclusiones (algo que NO debe incluirse), traduce a condicion negativa.
  Ejemplo: "no se consideran aquellas regularizadas mediante un plan de pago vigente" -> payment_plan_flag = false
- Si hay multiples condiciones en la definicion, combinalas todas con AND en una sola sql_rule.
  Ejemplo: status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false
- Usa el case EXACTO de los valores que aparecen en los ejemplos de la metadata tecnica.
  Si los ejemplos muestran 'UNPAID', usa 'UNPAID'. Si muestran false, usa false sin comillas.

Conceptos estandar:
{json.dumps(standard_concepts, indent=2, ensure_ascii=False)}

Metadata tecnica disponible:
{schema_text}

Formato obligatorio:
[
  {{
    "mapping_id": "DeudaVencidaMapping",
    "concept_label": "deuda",
    "table": "invoices",
    "columns": ["status", "due_date", "payment_plan_flag"],
    "value": "",
    "sql_rule": "status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false",
    "confidence": "high",
    "rationale": "La definicion indica: impagas (status=UNPAID), fecha superada (due_date < CURRENT_DATE), sin plan de pago (payment_plan_flag=false)."
  }}
]

Reglas:
- confidence debe ser high, medium o low.
- Si el mapping requiere varias columnas, incluilas todas en columns.
- Si no hay mapping claro para un concepto, no devuelvas una fila para ese concepto.
- No inventes columnas.
- No inventes valores que no aparezcan en la metadata tecnica.
"""

    llm = get_llm()
    response = llm.invoke(prompt)

    raw = response.content.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()

    raw_items = json.loads(raw)

    mappings = normalize_mapping_items(raw_items)

    save_mapping_hypotheses(mappings)

    return mappings


def mapping_to_turtle(mapping: dict):
    """
    Convierte un mapping aprobado a Turtle.

    Ejemplo conceptual:
    DeudaVencidaMapping a TechnicalMapping ;
      mapsConcept DeudaVencida ;
      mapsToTable invoices ;
      mapsToColumn invoices.status ;
      sqlRule "status = 'UNPAID'" .
    """
    concept_label = mapping.get("concept_label", "")
    concept_id = slugify(concept_label)

    mapping_id = mapping.get("mapping_id") or slugify(concept_label + "Mapping")

    table = mapping.get("table", "")
    columns = mapping.get("columns", [])

    if isinstance(columns, str):
        columns = [columns]

    turtle = ""

    turtle += f"ex:{mapping_id} a ex:TechnicalMapping ;\n"
    turtle += f"  ex:mapsConcept ex:{concept_id} ;\n"
    turtle += f'  ex:mappingStatus "{ttl_literal(mapping.get("mapping_status", ""))}" ;\n'
    turtle += f'  ex:confidence "{ttl_literal(mapping.get("confidence", ""))}" ;\n'
    turtle += f'  ex:inferenceRationale "{ttl_literal(mapping.get("rationale", ""))}"'

    if table:
        turtle += f" ;\n  ex:mapsToTable ex:{table_resource(table)}"

    for column in columns:
        if table and column:
            turtle += f" ;\n  ex:mapsToColumn ex:{column_resource(table, column)}"

    if mapping.get("value"):
        turtle += f' ;\n  ex:mapsToValue "{ttl_literal(mapping.get("value"))}"'

    if mapping.get("sql_rule"):
        turtle += f' ;\n  ex:sqlRule "{ttl_literal(mapping.get("sql_rule"))}"'

    turtle += " .\n\n"

    # Tambien dejamos la regla directamente en el concepto estandar.
    # Esto facilita que semantic_graph.py recupere la regla para Text-to-SQL.
    if mapping.get("sql_rule"):
        turtle += f"ex:{concept_id} ex:sqlRule \"{ttl_literal(mapping.get('sql_rule'))}\" .\n\n"

    return turtle


def prepare_publish_draft() -> tuple[str, list[dict]]:
    """
    Arma el Turtle del nuevo grafo aprobado y detecta conflictos de reglas SQL
    contra lo que ya esta publicado en el store.

    NO toca el store ni escribe el .ttl.

    Retorna:
        draft_turtle : Turtle completo del nuevo grafo (aun sin aplicar al store)
        conflicts    : lista de conflictos detectados (vacia si no hay ninguno)
    """
    from src.rule_conflict_resolver import detect_conflicts

    review_items = load_standard_review()
    mappings     = load_mapping_hypotheses()

    business_turtle = review_items_to_business_turtle(review_items)

    draft_turtle = business_turtle
    draft_turtle += "\n\n# Approved technical mappings\n\n"

    for mapping in mappings:
        if mapping.get("mapping_status") == "approved":
            draft_turtle += mapping_to_turtle(mapping)

    conflicts = detect_conflicts(draft_turtle)

    return draft_turtle, conflicts


def publish_with_resolutions(draft_turtle: str, conflicts: list[dict]) -> tuple[str, dict]:
    """
    Aplica las decisiones del usuario a los conflictos, luego publica al store.

    Si no habia conflictos, conflicts es [] y se publica el draft directamente.

    Pasos:
    1. Aplicar resoluciones al Turtle (reemplazar reglas segun decision del usuario).
    2. Borrar ex:sqlRule viejas del store (upsert limpio).
    3. Ingerir el Turtle final.
    4. Escribir el .ttl en disco.

    Retorna (final_turtle, ingest_report).
    """
    from src.rule_conflict_resolver import apply_resolutions

    final_turtle = apply_resolutions(conflicts, draft_turtle)

    PUBLISHED_GRAPH_PATH.parent.mkdir(exist_ok=True)
    PUBLISHED_GRAPH_PATH.write_text(final_turtle, encoding="utf-8")

    gs = get_graph_store()
    # Limpiar mappings tecnicos y reglas SQL viejos antes de reingerir.
    gs.remove_nodes_by_label("TechnicalMapping")
    gs.remove_predicate("http://example.com/semantic-layer#sqlRule")

    report = gs.ingest_turtle(final_turtle)
    logger.info(
        "[publish] grafo publicado ingerido en graph store — "
        "ingested=%d  skipped=%d",
        report["ingested"], report["skipped"],
    )

    return final_turtle, report


def publish_approved_semantic_graph() -> tuple[str, dict]:
    """
    Atajo para publicar directamente cuando no hay conflictos.

    Equivale a: draft, conflicts = prepare_publish_draft()
                publish_with_resolutions(draft, conflicts)

    Solo debe usarse cuando se sabe que el store esta en cero (reset previo).
    Para el flujo gobernado completo usar prepare_publish_draft() +
    resolucion de conflictos en la UI + publish_with_resolutions().
    """
    draft_turtle, conflicts = prepare_publish_draft()
    return publish_with_resolutions(draft_turtle, conflicts)


if __name__ == "__main__":
    mappings = generate_mapping_hypotheses()

    print("Mapping hypotheses:")
    print(json.dumps(mappings, indent=2, ensure_ascii=False))