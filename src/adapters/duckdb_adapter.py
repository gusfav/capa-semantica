"""
adapters/duckdb_adapter.py

Implementacion de DatabaseAdapter para DuckDB.

Todo lo especifico de DuckDB vive aqui:
- imports de duckdb
- sintaxis read_csv_auto
- information_schema de DuckDB
- manejo del archivo .duckdb y su WAL

Para migrar a otro motor (Postgres, SQLite, Snowflake, etc.)
basta con crear un nuevo archivo en src/adapters/ que implemente
DatabaseAdapter y cambiar el registro en src/database.py.
"""

import re
import duckdb
from pathlib import Path

from src.db_interface import DatabaseAdapter
from src.metadata_profiler import (
    build_and_save_technical_profile,
    load_technical_profile,
)

DB_PATH = "data/demo.duckdb"
DATA_DIR = Path("data")


# ---------------------------------------------------------------------------
# Helpers internos del adaptador
# ---------------------------------------------------------------------------

def _quote_ident(name: str) -> str:
    """Escapa un identificador SQL para DuckDB."""
    return '"' + name.replace('"', '""') + '"'


def _sanitize_table_name(value: str) -> str:
    """
    Convierte el nombre de un archivo CSV en nombre valido de tabla.

    Ejemplo: 'Customers File.csv' -> 'customers_file'
    """
    value = value.strip().lower()
    value = re.sub(r"[^a-zA-Z0-9_]+", "_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_")


def _table_exists(con, table_name: str) -> bool:
    """Retorna True si la tabla ya existe en el schema main."""
    result = con.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.tables
        WHERE table_schema = 'main'
          AND table_name = ?
        """,
        [table_name],
    ).fetchone()
    return result[0] > 0


def _all_table_names(con) -> list[str]:
    """Devuelve los nombres de todas las tablas del schema main."""
    rows = con.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        ORDER BY table_name
        """
    ).fetchall()
    return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# Adaptador
# ---------------------------------------------------------------------------

class DuckDBAdapter(DatabaseAdapter):
    """
    Adaptador DuckDB.

    Implementa DatabaseAdapter usando un archivo .duckdb local.
    Toda la logica especifica de DuckDB (sintaxis, tipos, WAL) esta aqui.
    """

    def __init__(self, db_path: str = DB_PATH):
        self._db_path = db_path

    def _connect(self):
        """Abre y retorna una conexion DuckDB. El llamador debe cerrarla."""
        return duckdb.connect(self._db_path)

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Borra el archivo .duckdb y su WAL. Los CSV no se tocan."""
        for path_str in [self._db_path, self._db_path + ".wal"]:
            p = Path(path_str)
            if p.exists():
                p.unlink()

    # ------------------------------------------------------------------
    # Carga de datos
    # ------------------------------------------------------------------

    def load_csv(self, csv_path: Path) -> dict:
        """
        Carga un unico CSV como tabla nueva.

        - Tabla existente → status='already_exists', sin tocar nada.
        - Tabla nueva → CREATE TABLE, regenera technical_profile.json.
        """
        csv_path = Path(csv_path)
        DATA_DIR.mkdir(exist_ok=True)
        Path("semantic").mkdir(exist_ok=True)

        table_name = _sanitize_table_name(csv_path.stem)
        con = self._connect()

        if _table_exists(con, table_name):
            con.close()
            return {"status": "already_exists", "table_name": table_name}

        safe_path = str(csv_path).replace("'", "''")
        con.execute(
            f"""
            CREATE TABLE {_quote_ident(table_name)} AS
            SELECT *
            FROM read_csv_auto('{safe_path}', HEADER=TRUE)
            """
        )

        rows = con.execute(
            f"SELECT COUNT(*) FROM {_quote_ident(table_name)}"
        ).fetchone()[0]

        build_and_save_technical_profile(
            con=con,
            table_names=_all_table_names(con),
        )

        con.close()
        return {"status": "loaded", "table_name": table_name, "rows": rows}

    def load_all_csvs(self, data_dir: Path) -> dict:
        """
        Carga (con CREATE OR REPLACE) todos los CSV de data_dir.

        Usado en reset completo / inicializacion masiva.
        Regenera technical_profile.json al final.
        """
        data_dir = Path(data_dir)
        data_dir.mkdir(exist_ok=True)
        Path("semantic").mkdir(exist_ok=True)

        csv_files = sorted(data_dir.glob("*.csv"))
        if not csv_files:
            raise FileNotFoundError(
                f"No encontre archivos CSV en: {data_dir}"
            )

        con = self._connect()
        table_names = []

        for csv_file in csv_files:
            table_name = _sanitize_table_name(csv_file.stem)
            table_names.append(table_name)
            safe_path = str(csv_file).replace("'", "''")
            con.execute(
                f"""
                CREATE OR REPLACE TABLE {_quote_ident(table_name)} AS
                SELECT *
                FROM read_csv_auto('{safe_path}', HEADER=TRUE)
                """
            )

        profile = build_and_save_technical_profile(
            con=con,
            table_names=table_names,
        )

        con.close()
        return profile

    # ------------------------------------------------------------------
    # Consultas
    # ------------------------------------------------------------------

    def get_schema_metadata(self) -> list[dict]:
        """
        Devuelve metadata tecnica enriquecida de todas las tablas.

        Combina information_schema de DuckDB con el technical_profile.json
        generado por metadata_profiler.
        """
        con = self._connect()

        tables = con.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'main'
            ORDER BY table_name
            """
        ).fetchall()

        technical_profile = load_technical_profile()
        profile_by_table = {
            t["table"]: t
            for t in technical_profile.get("tables", [])
        }

        metadata = []

        for (table_name,) in tables:
            columns = con.execute(
                """
                SELECT column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'main'
                  AND table_name = ?
                ORDER BY ordinal_position
                """,
                [table_name],
            ).fetchall()

            table_profile = profile_by_table.get(table_name, {})
            profile_columns = {
                c["name"]: c
                for c in table_profile.get("columns", [])
            }

            enriched_columns = []
            for column_name, data_type in columns:
                col_profile = profile_columns.get(column_name, {})
                enriched_columns.append({
                    "name": column_name,
                    "data_type": data_type,
                    "comment": col_profile.get("comment", ""),
                    "data_quality_note": col_profile.get("data_quality_note", ""),
                    "semantic_hint": col_profile.get("semantic_hint", ""),
                    "null_count": col_profile.get("null_count"),
                    "distinct_count": col_profile.get("distinct_count"),
                    "sample_values": col_profile.get("sample_values", []),
                    "min_value": col_profile.get("min_value"),
                    "max_value": col_profile.get("max_value"),
                })

            metadata.append({
                "table": table_name,
                "table_comment": table_profile.get("table_comment", ""),
                "row_count": table_profile.get("row_count"),
                "columns": enriched_columns,
            })

        con.close()
        return metadata

    def run_sql(self, sql: str):
        """Ejecuta SQL y retorna un pandas DataFrame."""
        con = self._connect()
        result = con.execute(sql).fetchdf()
        con.close()
        return result
