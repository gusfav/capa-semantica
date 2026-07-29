"""
agent.py

Orquesta:
- generacion SQL baseline
- generacion SQL con contexto semantico
- ejecucion SQL contra DuckDB

Cambio:
format_schema() ahora pasa al prompt comentarios tecnicos,
notas de calidad y ejemplos de valores.
"""

import json

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from src.db import get_schema_metadata, run_sql
from src.semantic_graph import get_semantic_context, build_mermaid_subgraph
from src.prompts import BASELINE_SQL_PROMPT, SEMANTIC_SQL_PROMPT

load_dotenv()


def format_schema(schema_metadata):
    """
    Convierte metadata tecnica enriquecida a texto para el LLM.
    """
    text = ""

    for table in schema_metadata:
        text += f"\nTabla: {table['table']}\n"

        if table.get("table_comment"):
            text += f"Comentario de tabla: {table['table_comment']}\n"

        if table.get("row_count") is not None:
            text += f"Cantidad de filas observadas: {table['row_count']}\n"

        text += "Columnas:\n"

        for column in table["columns"]:
            text += f"- {column['name']}: {column['data_type']}"

            if column.get("comment"):
                text += f" | Comentario: {column['comment']}"

            if column.get("data_quality_note"):
                text += f" | Calidad: {column['data_quality_note']}"

            if column.get("semantic_hint"):
                text += f" | Pista tecnica: {column['semantic_hint']}"

            if column.get("sample_values"):
                # json.dumps garantiza que booleanos queden como true/false
                # (minusculas) en lugar de True/False (Python title-case),
                # evitando que el LLM genere = FALSE en lugar de = false.
                text += f" | Ejemplos: {json.dumps(column['sample_values'], ensure_ascii=False)}"

            if column.get("min_value") is not None:
                text += f" | Min: {json.dumps(column['min_value'], ensure_ascii=False)}"

            if column.get("max_value") is not None:
                text += f" | Max: {json.dumps(column['max_value'], ensure_ascii=False)}"

            text += "\n"

    return text


def get_llm():
    """
    Instancia el LLM.
    """
    return ChatOpenAI(model="gpt-4o-mini", temperature=0)


def clean_sql(sql: str):
    """
    Limpia markdown si el LLM devuelve ```sql.
    """
    return sql.replace("```sql", "").replace("```", "").strip()


def generate_baseline_sql(question: str):
    """
    Genera SQL usando solo metadata tecnica enriquecida.
    """
    schema = format_schema(get_schema_metadata())

    prompt = BASELINE_SQL_PROMPT.format(
        question=question,
        schema=schema
    )

    llm = get_llm()
    response = llm.invoke(prompt)

    return clean_sql(response.content)


# Posibles valores de "semantic_status" en el resultado de execute_question:
#   "ok"               - conceptos encontrados con reglas SQL aprobadas
#   "no_rules"         - conceptos encontrados pero sin reglas SQL (mappings no aprobados)
#   "not_found"        - ningún concepto de la pregunta está en el grafo publicado
#   "baseline"         - modo sin grafo semántico


def generate_semantic_sql(question: str):
    """
    Genera SQL usando metadata tecnica enriquecida + contexto semantico RDF.

    Retorna:
        sql              : string SQL generado (vacio si se bloquea)
        semantic_context : texto del contexto enviado al LLM
        mermaid_graph    : diagrama Mermaid de trazabilidad
        selected_concepts: lista de conceptos encontrados
        semantic_status  : "ok" | "no_rules" | "not_found"
    """
    schema = format_schema(get_schema_metadata())
    semantic_context, selected_concepts = get_semantic_context(question)

    # Caso 1: no se encontro ningun concepto en el grafo
    if not selected_concepts:
        # Extraer los terminos de la pregunta para mostrarlos en el mensaje
        mermaid_graph = build_mermaid_subgraph(selected_concepts)
        return "", semantic_context, mermaid_graph, selected_concepts, "not_found"

    # Caso 2: hay conceptos pero ninguno tiene reglas SQL (mappings no aprobados)
    has_rules = any(c.get("sql_rules") for c in selected_concepts)
    if not has_rules:
        mermaid_graph = build_mermaid_subgraph(selected_concepts)
        return "", semantic_context, mermaid_graph, selected_concepts, "no_rules"

    # Caso 3: conceptos con reglas SQL — generar SQL normalmente
    prompt = SEMANTIC_SQL_PROMPT.format(
        question=question,
        schema=schema,
        semantic_context=semantic_context
    )

    llm = get_llm()
    response = llm.invoke(prompt)
    mermaid_graph = build_mermaid_subgraph(selected_concepts)

    return clean_sql(response.content), semantic_context, mermaid_graph, selected_concepts, "ok"


def execute_question(question: str, use_semantic_context: bool):
    """
    Funcion principal llamada desde Streamlit.

    Retorna un dict con:
      use_semantic_context : bool
      semantic_status      : "ok" | "no_rules" | "not_found" | "baseline"
      sql                  : string SQL (vacio si bloqueado)
      result               : DataFrame o None si bloqueado
      semantic_context     : string
      mermaid_graph        : string
      blocked_reason       : mensaje legible si semantic_status != "ok"/"baseline"
    """
    if use_semantic_context:
        sql, semantic_context, mermaid_graph, selected_concepts, semantic_status = (
            generate_semantic_sql(question)
        )

        # Si el status no es "ok" bloqueamos: no ejecutamos SQL ni llamamos al LLM
        if semantic_status != "ok":
            if semantic_status == "not_found":
                blocked_reason = (
                    f"No encontré ningún concepto relacionado con tu pregunta en el grafo publicado. "
                    f"Para poder responder, primero definí el término en el glosario Word, "
                    f"procesá el documento y publicá el grafo semántico."
                )
            else:  # no_rules
                concept_labels = ", ".join(
                    f"'{c['label']}'" for c in selected_concepts
                )
                blocked_reason = (
                    f"Encontré los conceptos {concept_labels} en el grafo, pero ninguno tiene "
                    f"mappings técnicos aprobados. "
                    f"Aprobá los mappings en el paso 4 y volvé a publicar el grafo."
                )

            return {
                "use_semantic_context": use_semantic_context,
                "semantic_status":      semantic_status,
                "sql":                  "",
                "result":               None,
                "semantic_context":     semantic_context,
                "mermaid_graph":        mermaid_graph,
                "blocked_reason":       blocked_reason,
            }

    else:
        sql            = generate_baseline_sql(question)
        semantic_context = ""
        mermaid_graph    = ""
        semantic_status  = "baseline"

    result = run_sql(sql)

    return {
        "use_semantic_context": use_semantic_context,
        "semantic_status":      semantic_status,
        "sql":                  sql,
        "result":               result,
        "semantic_context":     semantic_context,
        "mermaid_graph":        mermaid_graph,
        "blocked_reason":       "",
    }


if __name__ == "__main__":
    question = "Cual es la morosidad de clientes residenciales activos?"

    result = execute_question(
        question=question,
        use_semantic_context=True
    )

    print(result["sql"])
    print(result["result"])
    print(result["semantic_context"])
    print(result["mermaid_graph"])