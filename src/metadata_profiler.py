"""
metadata_profiler.py

Este modulo agrega una capa de profiling tecnico sobre las tablas cargadas en DuckDB.

Objetivo:
- Explorar automaticamente cada tabla.
- Calcular metricas simples por columna.
- Pedirle al LLM comentarios tecnicos.
- Guardar esa metadata enriquecida en semantic/technical_profile.json.

Importante:
Esto NO reemplaza a la capa semantica de negocio.
Es metadata tecnica enriquecida, inferida desde datos y nombres de columnas.
"""

import json
from pathlib import Path
from datetime import date, datetime
from decimal import Decimal

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

load_dotenv()

# Archivo donde se persiste el perfil tecnico enriquecido.
PROFILE_PATH = Path("semantic/technical_profile.json")


def quote_ident(name: str) -> str:
    """
    Protege nombres de tablas o columnas para usarlos en SQL DuckDB.

    Ejemplo:
    customer_type -> "customer_type"

    Esto evita problemas si una columna tuviera espacios,
    mayusculas o caracteres especiales.
    """
    return '"' + name.replace('"', '""') + '"'


def make_json_safe(value):
    """
    Convierte valores que pueden venir desde DuckDB a tipos serializables en JSON.

    Por ejemplo:
    - date -> string ISO
    - datetime -> string ISO
    - Decimal -> float
    """
    if isinstance(value, (datetime, date)):
        return value.isoformat()

    if isinstance(value, Decimal):
        return float(value)

    return value


def load_technical_profile():
    """
    Lee semantic/technical_profile.json si existe.

    Si todavia no existe, devuelve una estructura vacia.
    Esto permite que la app no falle antes de inicializar DuckDB.
    """
    if not PROFILE_PATH.exists():
        return {"tables": []}

    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def save_technical_profile(profile: dict):
    """
    Guarda el perfil tecnico enriquecido en semantic/technical_profile.json.
    """
    PROFILE_PATH.parent.mkdir(exist_ok=True)

    PROFILE_PATH.write_text(
        json.dumps(profile, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )


def get_llm():
    """
    Crea el cliente del LLM.

    Usa la misma logica que tu demo actual:
    - ChatOpenAI
    - modelo gpt-4o-mini
    - temperature 0 para respuestas estables
    """
    return ChatOpenAI(model="gpt-4o-mini", temperature=0)


def get_table_columns(con, table_name: str):
    """
    Obtiene columnas y tipos desde information_schema de DuckDB.
    """
    rows = con.execute(
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'main'
          AND table_name = ?
        ORDER BY ordinal_position
        """,
        [table_name]
    ).fetchall()

    return [
        {
            "name": row[0],
            "data_type": row[1]
        }
        for row in rows
    ]


def profile_column(con, table_name: str, column_name: str, data_type: str):
    """
    Calcula un mini perfil tecnico de una columna.

    Incluye:
    - cantidad de nulos
    - cantidad de valores distintos
    - ejemplos de valores
    - min y max cuando DuckDB lo permite
    """
    table_sql = quote_ident(table_name)
    column_sql = quote_ident(column_name)

    # Cantidad de valores nulos.
    null_count = con.execute(
        f"""
        SELECT COUNT(*)
        FROM {table_sql}
        WHERE {column_sql} IS NULL
        """
    ).fetchone()[0]

    # Cantidad de valores distintos.
    distinct_count = con.execute(
        f"""
        SELECT COUNT(DISTINCT {column_sql})
        FROM {table_sql}
        """
    ).fetchone()[0]

    # Algunos valores de ejemplo para ayudar al LLM.
    sample_rows = con.execute(
        f"""
        SELECT DISTINCT {column_sql}
        FROM {table_sql}
        WHERE {column_sql} IS NOT NULL
        LIMIT 5
        """
    ).fetchall()

    sample_values = [
        make_json_safe(row[0])
        for row in sample_rows
    ]

    # Min y max pueden servir para fechas, montos, ids, etc.
    # En algunos tipos podria fallar, por eso va dentro de try/except.
    min_value = None
    max_value = None

    try:
        min_value, max_value = con.execute(
            f"""
            SELECT MIN({column_sql}), MAX({column_sql})
            FROM {table_sql}
            """
        ).fetchone()

        min_value = make_json_safe(min_value)
        max_value = make_json_safe(max_value)

    except Exception:
        # Si DuckDB no puede calcular MIN/MAX para algun tipo,
        # simplemente dejamos esos campos vacios.
        pass

    return {
        "name": column_name,
        "data_type": data_type,
        "null_count": null_count,
        "distinct_count": distinct_count,
        "sample_values": sample_values,
        "min_value": min_value,
        "max_value": max_value,
    }


def profile_table(con, table_name: str):
    """
    Calcula el perfil tecnico base de una tabla.

    Incluye:
    - cantidad de filas
    - perfil de cada columna
    """
    table_sql = quote_ident(table_name)

    row_count = con.execute(
        f"""
        SELECT COUNT(*)
        FROM {table_sql}
        """
    ).fetchone()[0]

    columns = get_table_columns(con, table_name)

    profiled_columns = []

    for column in columns:
        column_profile = profile_column(
            con=con,
            table_name=table_name,
            column_name=column["name"],
            data_type=column["data_type"]
        )

        profiled_columns.append(column_profile)

    return {
        "table": table_name,
        "row_count": row_count,
        "columns": profiled_columns,
    }


def fallback_comments(table_profile: dict):
    """
    Genera comentarios simples sin LLM.

    Esto sirve como mecanismo de respaldo si:
    - falta OPENAI_API_KEY
    - falla el LLM
    - el LLM devuelve JSON invalido

    La demo no se rompe: simplemente genera comentarios mas basicos.
    """
    table_name = table_profile["table"]

    return {
        "table_comment": (
            f"Tabla tecnica llamada {table_name}. "
            f"Comentario generado automaticamente a partir del perfil de datos."
        ),
        "columns": [
            {
                "name": column["name"],
                "comment": (
                    f"Columna {column['name']} de tipo {column['data_type']}."
                ),
                "data_quality_note": (
                    f"Nulos: {column['null_count']}. "
                    f"Valores distintos: {column['distinct_count']}."
                ),
                "semantic_hint": (
                    "Revisar con negocio antes de usar como definicion semantica formal."
                )
            }
            for column in table_profile["columns"]
        ]
    }


def generate_comments_with_llm(table_profile: dict):
    """
    Le pide al LLM comentarios tecnicos para la tabla y sus columnas.

    Importante:
    El prompt le pide explicitamente que NO invente reglas de negocio.
    Solo debe producir hipotesis tecnicas basadas en:
    - nombre de tabla
    - nombre de columna
    - tipo de dato
    - valores observados
    - profiling basico
    """
    prompt = f"""
Sos un especialista en data profiling, metadata tecnica y data governance.

A partir del siguiente perfil tecnico de una tabla DuckDB, propone comentarios utiles para documentar
la tabla y sus columnas.

Importante:
- No inventes reglas de negocio.
- No inventes significados que no se desprendan del nombre, tipo y valores observados.
- Diferencia observaciones tecnicas de definiciones de negocio.
- Si una columna parece identificador, fecha, monto, estado o categoria, podes indicarlo como hipotesis tecnica.
- Devolve exclusivamente JSON valido, sin markdown.

Formato obligatorio:
{{
  "table_comment": "comentario breve de la tabla",
  "columns": [
    {{
      "name": "nombre_columna",
      "comment": "comentario tecnico de la columna",
      "data_quality_note": "nota breve de calidad de datos",
      "semantic_hint": "posible pista semantica, aclarando si es inferida"
    }}
  ]
}}

Perfil tecnico:
{json.dumps(table_profile, indent=2, ensure_ascii=False)}
"""

    try:
        llm = get_llm()
        response = llm.invoke(prompt)

        raw = response.content.strip()
        raw = raw.replace("```json", "").replace("```", "").strip()

        return json.loads(raw)

    except Exception:
        # Si algo falla, seguimos con comentarios basicos.
        return fallback_comments(table_profile)


def enrich_table_profile(table_profile: dict):
    """
    Combina:
    - metricas calculadas por DuckDB
    - comentarios generados por LLM

    Devuelve una tabla enriquecida lista para guardar en JSON
    y luego convertir a RDF/Turtle.
    """
    comments = generate_comments_with_llm(table_profile)

    comments_by_column = {
        column["name"]: column
        for column in comments.get("columns", [])
    }

    enriched_columns = []

    for column in table_profile["columns"]:
        generated = comments_by_column.get(column["name"], {})

        enriched_columns.append({
            **column,
            "comment": generated.get("comment", ""),
            "data_quality_note": generated.get("data_quality_note", ""),
            "semantic_hint": generated.get("semantic_hint", "")
        })

    return {
        **table_profile,
        "table_comment": comments.get("table_comment", ""),
        "columns": enriched_columns
    }


def build_technical_profile(con, table_names: list[str]):
    """
    Ejecuta el profiling para todas las tablas indicadas.
    """
    tables = []

    for table_name in table_names:
        table_profile = profile_table(con, table_name)
        enriched_profile = enrich_table_profile(table_profile)

        tables.append(enriched_profile)

    return {
        "tables": tables
    }


def build_and_save_technical_profile(con, table_names: list[str]):
    """
    Funcion principal del modulo.

    Se llama desde initialize_database() en db.py.

    Hace:
    1. profiling de tablas
    2. enriquecimiento con LLM
    3. guardado en semantic/technical_profile.json
    """
    profile = build_technical_profile(con, table_names)
    save_technical_profile(profile)

    return profile