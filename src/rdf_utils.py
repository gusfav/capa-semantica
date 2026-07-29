import re


def sanitize_id(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-zA-Z0-9_]+", "_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_")


def table_resource(table_name: str) -> str:
    return f"Table_{sanitize_id(table_name)}"


def column_resource(table_name: str, column_name: str) -> str:
    return f"Column_{sanitize_id(table_name)}_{sanitize_id(column_name)}"