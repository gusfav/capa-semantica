"""
semantic_graph.py

Recupera contexto semantico para Text-to-SQL consultando el graph store.

Cambio arquitectural:
- Antes: cargaba .ttl en un Graph RDFLib en RAM en cada llamada.
- Ahora: consulta el GraphStoreAdapter (Neo4j por defecto) via Cypher.

El grafo publicado se ingiere al store en el momento de publicacion
(mapping_hypothesis_builder.publish_approved_semantic_graph).
Los .ttl siguen existiendo como formato de intercambio legible.
"""

import unicodedata
import logging
from pathlib import Path

from src.graph_store import get_graph_store

logger = logging.getLogger(__name__)

EX = "http://example.com/semantic-layer#"


def normalize_text(text: str) -> str:
    """
    Normaliza texto para matching deterministico:
    - minusculas
    - sin acentos
    """
    text = text.lower().strip()
    text = unicodedata.normalize("NFD", text)
    text = "".join(
        char for char in text if unicodedata.category(char) != "Mn"
    )
    return text


def term_matches_question(term: str, question: str) -> bool:
    """
    Matching deterministico entre un termino de negocio y la pregunta.

    Permite:
    - match exacto de frase
    - match por palabras individuales con prefijo
    """
    term_norm     = normalize_text(term)
    question_norm = normalize_text(question)

    if term_norm in question_norm:
        return True

    term_words     = term_norm.split()
    question_words = question_norm.split()

    for term_word in term_words:
        found = any(
            qw.startswith(term_word) or term_word.startswith(qw)
            for qw in question_words
        )
        if not found:
            return False

    return True


def get_standard_concepts_with_terms() -> list[dict]:
    """
    Recupera conceptos estandar y sus terminos asociados desde el graph store.

    Devuelve:
    [
      {
        "uri":        str,
        "id":         str,
        "label":      str,
        "definition": str,
        "terms":      list[str],   # label estandar + sinonimos
        "sql_rules":  list[str],
      }
    ]
    """
    gs = get_graph_store()

    # --- Conceptos estandar ---
    concepts_query = (
        "MATCH (c:StandardBusinessConcept) "
        "RETURN c.uri AS concept, c.label AS label, "
        "c.businessDefinition AS definition"
    )
    concept_rows = gs.query_sparql(concepts_query)

    if not concept_rows:
        logger.warning(
            "[semantic-graph] No se encontraron conceptos estandar en el store. "
            "Verificar que el grafo fue publicado e ingerido."
        )

    # Deduplicar por URI: el store puede tener el mismo concepto ingerido
    # desde multiples .ttl (business_graph + published_semantic_graph).
    seen_uris: set[str] = set()
    concepts = []

    for row in concept_rows:
        concept_uri = row.get("concept", "")

        if concept_uri in seen_uris:
            continue
        seen_uris.add(concept_uri)

        concept_label = row.get("label", "")
        definition    = row.get("definition", "")
        concept_id    = concept_uri.split("#")[-1]

        # --- Sinonimos del concepto ---
        synonyms_query = (
            "MATCH (t:BusinessTerm)-[:SYNONYM_OF]->"
            f"(:StandardBusinessConcept {{uri: '{concept_uri}'}}) "
            "RETURN t.label AS termLabel"
        )
        synonym_rows = gs.query_sparql(synonyms_query)
        # Deduplicar terminos por si el sinonimo aparece en multiples grafos
        seen_terms: dict[str, str] = {concept_label.lower(): concept_label}
        for r in synonym_rows:
            lbl = r.get("termLabel", "")
            if lbl and lbl.lower() not in seen_terms:
                seen_terms[lbl.lower()] = lbl
        terms = list(seen_terms.values())

        # --- Reglas SQL aprobadas ---
        rules_query = (
            f"MATCH (c:StandardBusinessConcept {{uri: '{concept_uri}'}}) "
            "WHERE c.sqlRule IS NOT NULL "
            "RETURN DISTINCT c.sqlRule AS sqlRule"
        )
        rule_rows = gs.query_sparql(rules_query)
        sql_rules = list({r["sqlRule"] for r in rule_rows if "sqlRule" in r})

        concepts.append({
            "uri":        concept_uri,
            "id":         concept_id,
            "label":      concept_label,
            "definition": definition,
            "terms":      terms,
            "sql_rules":  sql_rules,
        })

    return concepts


def get_semantic_context(question: str) -> tuple[str, list[dict]]:
    """
    Dada una pregunta, busca conceptos estandar relacionados en el store.

    Resolucion: sinonimo -> concepto estandar -> regla SQL aprobada.

    Retorna (context_str, selected_concepts).
    """
    concepts = get_standard_concepts_with_terms()
    selected = []

    for concept in concepts:
        for term in concept.get("terms", []):
            if term_matches_question(term, question):
                selected.append(concept)
                break

    context = ""
    for item in selected:
        terms = ", ".join(item.get("terms", []))
        rules = item.get("sql_rules", [])

        context += (
            f"\nConcepto estandar: {item['label']}\n"
            f"Terminos asociados: {terms}\n"
            f"Definicion: {item['definition']}\n"
        )
        for rule in rules:
            context += f"Regla SQL obligatoria: {rule}\n"

    return context.strip(), selected


def _mermaid_safe(text: str) -> str:
    """
    Escapa texto para usarlo dentro de un label de nodo Mermaid.

    Mermaid rompe silenciosamente cuando el label contiene:
    - '<' o '>'  (interpretados como HTML)
    - '"'        (cierra el string del label)
    - '(' o ')'  (ambiguos en algunos parsers)

    Estrategia: envolver el label en comillas dobles y reemplazar
    los caracteres problemáticos por equivalentes seguros.
    """
    text = text.replace('"', "'")          # comillas dobles → simples
    text = text.replace("<", "menor que")  # < → texto plano
    text = text.replace(">", "mayor que")  # > → texto plano
    return text


def build_mermaid_subgraph(selected_concepts: list[dict]) -> str:
    """
    Genera subgrafo Mermaid para explicar que conceptos y reglas se usaron.

    Muestra: pregunta -> terminos -> concepto estandar -> regla SQL.
    """
    if not selected_concepts:
        return (
            "flowchart LR\n"
            ' Q["Pregunta de negocio"] --> N["No se encontraron conceptos publicados"]'
        )

    mermaid = 'flowchart LR\n Q["Pregunta de negocio"]\n'

    seen_ids: set[str] = set()
    for concept in selected_concepts:
        concept_id = concept["id"]
        if concept_id in seen_ids:
            continue
        seen_ids.add(concept_id)
        label      = _mermaid_safe(concept["label"])

        mermaid += f' Q --> {concept_id}["Concepto: {label}"]\n'

        for idx, term in enumerate(concept.get("terms", [])):
            term_id   = f"{concept_id}_TERM_{idx}"
            safe_term = _mermaid_safe(term)
            mermaid += f' {term_id}["Termino: {safe_term}"] --> {concept_id}\n'

        for idx, rule in enumerate(concept.get("sql_rules", [])):
            rule_id   = f"{concept_id}_RULE_{idx}"
            safe_rule = _mermaid_safe(rule)
            mermaid += f' {concept_id} --> {rule_id}["Regla SQL: {safe_rule}"]\n'

    return mermaid.strip()


# ---------------------------------------------------------------------------
# Utilidad: forzar carga inicial desde .ttl si el store esta vacio
# ---------------------------------------------------------------------------

def bootstrap_graph_store_if_empty() -> bool:
    """
    Si el store esta vacio, intenta ingerir los .ttl existentes.

    Util al arrancar la app: si el store de Oxigraph no tiene datos
    pero los .ttl ya existen (generados en sesiones anteriores),
    los ingiere automaticamente para no perder trabajo previo.

    Retorna True si se ingirieron archivos, False si el store ya tenia datos.
    """
    gs = get_graph_store()

    # Verificar si el store ya tiene algo.
    probe = gs.query_sparql(
        "MATCH (c:StandardBusinessConcept) RETURN c.uri AS s LIMIT 1"
    )
    if probe:
        logger.info("[graph-store] store ya tiene datos, bootstrap omitido.")
        return False

    ingested_any = False

    ttl_files = [
        Path("semantic/ontology.ttl"),
        Path("semantic/technical_graph.ttl"),
        Path("semantic/published_semantic_graph.ttl"),
        Path("semantic/business_graph.ttl"),
    ]

    for ttl_path in ttl_files:
        if ttl_path.exists():
            turtle_str = ttl_path.read_text(encoding="utf-8")
            report = gs.ingest_turtle(turtle_str)
            logger.info(
                "[graph-store] bootstrap desde %s — ingested=%d skipped=%d",
                ttl_path.name,
                report["ingested"],
                report["skipped"],
            )
            ingested_any = True

    return ingested_any


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    bootstrap_graph_store_if_empty()

    question = "Cual es la morosidad de clientes residenciales activos?"
    context, selected = get_semantic_context(question)

    print(context)
    print()
    print(build_mermaid_subgraph(selected))
