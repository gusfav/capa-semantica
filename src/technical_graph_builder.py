"""
technical_graph_builder.py

Responsabilidad:
- Tomar la metadata tecnica enriquecida desde DuckDB.
- Convertirla a RDF/Turtle.
- Guardarla en semantic/technical_graph.ttl.
- Ingerir el grafo en el GraphStore (Oxigraph).
"""

import logging
from pathlib import Path

from src.db import get_schema_metadata
from src.graph_store import get_graph_store
from src.rdf_utils import table_resource, column_resource

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
TECHNICAL_GRAPH_PATH = BASE_DIR / "semantic" / "technical_graph.ttl"


def ttl_literal(value):
    """
    Escapa valores para que sean seguros dentro de Turtle.

    Ejemplo:
    texto con "comillas" -> texto con \"comillas\"
    """
    if value is None:
        return ""

    value = str(value)
    value = value.replace("\\", "\\\\")
    value = value.replace('"', '\\"')
    value = value.replace("\n", " ")

    return value


def build_technical_graph_from_dwh():
    """
    Genera el RDF tecnico desde la metadata enriquecida.

    Flujo:
    1. Lee get_schema_metadata().
    2. Recorre tablas y columnas.
    3. Genera Turtle.
    4. Guarda semantic/technical_graph.ttl.
    5. Ingiere en el GraphStore (Oxigraph).

    Retorna (turtle, ingest_report).
    """
    TECHNICAL_GRAPH_PATH.parent.mkdir(exist_ok=True)

    schema_metadata = get_schema_metadata()

    turtle = """
@prefix ex: <http://example.com/semantic-layer#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""

    for table in schema_metadata:
        table_name = table["table"]
        table_id = table_resource(table_name)

        # Nodo RDF de tabla fisica.
        turtle += f'ex:{table_id} a ex:Table ;\n'
        turtle += f'  rdfs:label "{ttl_literal(table_name)}"'

        # Comentario tecnico de tabla generado por profiling + LLM.
        if table.get("table_comment"):
            turtle += (
                f' ;\n  ex:tableComment '
                f'"{ttl_literal(table["table_comment"])}"'
            )

        # Cantidad de filas observadas.
        if table.get("row_count") is not None:
            turtle += (
                f' ;\n  ex:rowCount '
                f'"{table["row_count"]}"^^xsd:integer'
            )

        turtle += " .\n\n"

        for column in table["columns"]:
            column_name = column["name"]
            data_type = column["data_type"]
            column_id = column_resource(table_name, column_name)

            # Nodo RDF de columna fisica.
            turtle += f'ex:{column_id} a ex:Column ;\n'
            turtle += f'  rdfs:label "{ttl_literal(column_name)}" ;\n'
            turtle += f'  ex:belongsToTable ex:{table_id} ;\n'
            turtle += f'  ex:dataType "{ttl_literal(data_type)}"'

            # Comentario tecnico de columna.
            if column.get("comment"):
                turtle += (
                    f' ;\n  ex:columnComment '
                    f'"{ttl_literal(column["comment"])}"'
                )

            # Nota de calidad: nulos, cardinalidad, observaciones, etc.
            if column.get("data_quality_note"):
                turtle += (
                    f' ;\n  ex:dataQualityNote '
                    f'"{ttl_literal(column["data_quality_note"])}"'
                )

            # Pista semantica tecnica inferida.
            # Ejemplo: "parece representar una fecha de vencimiento".
            if column.get("semantic_hint"):
                turtle += (
                    f' ;\n  ex:semanticHint '
                    f'"{ttl_literal(column["semantic_hint"])}"'
                )

            # Cantidad de nulos.
            if column.get("null_count") is not None:
                turtle += (
                    f' ;\n  ex:nullCount '
                    f'"{column["null_count"]}"^^xsd:integer'
                )

            # Cantidad de valores distintos.
            if column.get("distinct_count") is not None:
                turtle += (
                    f' ;\n  ex:distinctCount '
                    f'"{column["distinct_count"]}"^^xsd:integer'
                )

            # Ejemplos de valores observados.
            if column.get("sample_values"):
                samples = ", ".join(
                    [str(value) for value in column["sample_values"]]
                )

                turtle += (
                    f' ;\n  ex:sampleValues '
                    f'"{ttl_literal(samples)}"'
                )

            turtle += " .\n\n"

    with open(TECHNICAL_GRAPH_PATH, "w", encoding="utf-8") as file:
        file.write(turtle)

    # Limpiar nodos tecnicos viejos antes de reingerir para evitar acumulacion.
    removed_tables  = gs.remove_nodes_by_label("Table")
    removed_columns = gs.remove_nodes_by_label("Column")
    logger.info(
        "[technical-graph] limpieza previa a ingest — "
        "Table: %d, Column: %d eliminados",
        removed_tables, removed_columns,
    )

    report = gs.ingest_turtle(turtle)
    logger.info(
        "[technical-graph] ingerido en graph store — ingested=%d  skipped=%d",
        report["ingested"], report["skipped"],
    )

    return turtle, report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    turtle, report = build_technical_graph_from_dwh()
    print(f"ingested={report['ingested']}  skipped={report['skipped']}")
    print(turtle)