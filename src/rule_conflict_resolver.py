"""
rule_conflict_resolver.py

Detecta y resuelve conflictos entre reglas SQL ya publicadas en el graph store
y las nuevas reglas que vienen de un grafo recien aprobado.

Flujo:
1. Para cada concepto estandar que tiene ex:sqlRule en el nuevo grafo,
   verificar si ya existe una ex:sqlRule distinta en el store.
2. Si existe y es identica -> redundant (no hacer nada).
3. Si existe y es diferente -> llamar al LLM para clasificar:
      - complement : la nueva condicion extiende la vieja con AND
      - conflict   : las reglas se contradicen (requiere decision del usuario)
      - redundant  : la nueva es subconjunto de la vieja (no hacer nada)
4. Persistir decisiones en semantic/sql_rule_conflicts.json.
5. La publicacion final solo se ejecuta cuando todos los conflictos
   tienen una resolucion confirmada por el usuario.

Estructura de un conflicto en el JSON:
{
  "conflict_id"   : "Deuda_sqlRule",
  "concept_uri"   : "http://example.com/semantic-layer#Deuda",
  "concept_label" : "deuda",
  "rule_existing" : "status = 'UNPAID' AND payment_plan_flag = false",
  "rule_new"      : "status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false",
  "llm_decision"  : "complement",
  "llm_rationale" : "La nueva regla agrega la condicion temporal due_date < CURRENT_DATE...",
  "llm_merged"    : "status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = false",
  "user_decision" : null,   # null = pendiente, "accept_new" | "keep_existing" | "use_merged" | "edit"
  "user_rule"     : null,   # si el usuario edita manualmente
  "resolved"      : false
}
"""

import json
import logging
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from src.graph_store import get_graph_store

logger = logging.getLogger(__name__)

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
CONFLICTS_PATH = BASE_DIR / "semantic" / "sql_rule_conflicts.json"

SQL_RULE_URI = "http://example.com/semantic-layer#sqlRule"


def get_llm():
    return ChatOpenAI(model="gpt-4o-mini", temperature=0)


# ---------------------------------------------------------------------------
# Persistencia
# ---------------------------------------------------------------------------

def load_conflicts() -> list[dict]:
    if not CONFLICTS_PATH.exists():
        return []
    return json.loads(CONFLICTS_PATH.read_text(encoding="utf-8"))


def save_conflicts(conflicts: list[dict]):
    CONFLICTS_PATH.parent.mkdir(exist_ok=True)
    CONFLICTS_PATH.write_text(
        json.dumps(conflicts, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Deteccion de conflictos
# ---------------------------------------------------------------------------

def _get_existing_sql_rules() -> dict[str, str]:
    """
    Consulta el store y devuelve {concept_uri: sql_rule} para todos los
    conceptos estandar que ya tienen ex:sqlRule publicada.
    """
    gs = get_graph_store()
    rows = gs.query_sparql(
        "MATCH (c:StandardBusinessConcept) "
        "WHERE c.sqlRule IS NOT NULL "
        "RETURN c.uri AS concept, c.sqlRule AS rule"
    )
    return {r["concept"]: r["rule"] for r in rows if "concept" in r and "rule" in r}


def _extract_sql_rules_from_turtle(turtle_str: str) -> dict[str, str]:
    """
    Parsea el Turtle del nuevo grafo y extrae {concept_uri: sql_rule}
    solo para triples (concept, ex:sqlRule, rule) donde concept es
    StandardBusinessConcept.

    Usa rdflib para parsear sin depender del store.
    """
    from rdflib import Graph, URIRef, Literal
    from rdflib.namespace import RDF

    g = Graph()
    g.parse(data=turtle_str, format="turtle")

    type_pred   = RDF.type
    std_concept = URIRef("http://example.com/semantic-layer#StandardBusinessConcept")
    sql_rule_pred = URIRef(SQL_RULE_URI)

    standard_uris = {
        str(s)
        for s, _, o in g.triples((None, type_pred, std_concept))
    }

    rules = {}
    for s, _, o in g.triples((None, sql_rule_pred, None)):
        if str(s) in standard_uris and isinstance(o, Literal):
            rules[str(s)] = str(o)

    return rules


def _get_concept_label(concept_uri: str) -> str:
    """Recupera rdfs:label del concepto desde el store."""
    gs = get_graph_store()
    rows = gs.query_sparql(
        f"MATCH (c {{uri: '{concept_uri}'}}) RETURN c.label AS label"
    )
    if rows and "label" in rows[0]:
        return rows[0]["label"]
    return concept_uri.split("#")[-1]


# ---------------------------------------------------------------------------
# Clasificacion LLM
# ---------------------------------------------------------------------------

def _classify_conflict_with_llm(
    concept_label: str,
    rule_existing: str,
    rule_new: str,
) -> dict:
    """
    Pide al LLM que clasifique la relacion entre dos reglas SQL del mismo concepto.

    Retorna:
    {
      "decision"  : "complement" | "conflict" | "redundant",
      "rationale" : str,
      "merged"    : str  # regla fusionada propuesta (puede ser igual a rule_new si complement)
    }
    """
    prompt = f"""
Sos un experto en data governance y reglas SQL de negocio.

Se esta actualizando la regla SQL del concepto de negocio "{concept_label}".

Regla EXISTENTE en el sistema:
  {rule_existing}

Regla NUEVA propuesta:
  {rule_new}

Tu tarea es clasificar la relacion entre ambas reglas y proponer como resolverlo.

Clasificaciones posibles:
- "complement": la nueva regla agrega condiciones que la existente no tenia (la extiende).
  Ejemplo: existente = "status = 'UNPAID'", nueva = "status = 'UNPAID' AND due_date < CURRENT_DATE"
- "conflict": las reglas se contradicen o aplican criterios incompatibles sobre el mismo concepto.
  Ejemplo: existente = "status = 'ACTIVE'", nueva = "status = 'INACTIVE'"
- "redundant": la nueva regla es equivalente o subconjunto de la existente. No hay cambio util.

Responde exclusivamente con JSON valido, sin markdown:
{{
  "decision": "complement" | "conflict" | "redundant",
  "rationale": "explicacion breve de por que tomaste esa decision",
  "merged": "regla SQL final propuesta como resolucion optima (combina ambas si complement, elige la mas restrictiva si conflict, mantiene existente si redundant)"
}}
"""
    llm = get_llm()
    response = llm.invoke(prompt)
    raw = response.content.strip().replace("```json", "").replace("```", "").strip()
    return json.loads(raw)


# ---------------------------------------------------------------------------
# Funcion principal
# ---------------------------------------------------------------------------

def detect_conflicts(new_turtle: str) -> list[dict]:
    """
    Compara las ex:sqlRule del nuevo grafo contra las del store.

    Para cada concepto con regla diferente, llama al LLM para clasificar
    el conflicto y persiste el resultado en sql_rule_conflicts.json.

    Retorna la lista de conflictos detectados (puede ser vacia).
    """
    existing_rules = _get_existing_sql_rules()
    new_rules      = _extract_sql_rules_from_turtle(new_turtle)

    conflicts = []

    for concept_uri, new_rule in new_rules.items():
        existing_rule = existing_rules.get(concept_uri)

        # Sin regla previa: no hay conflicto, ingest normal.
        if existing_rule is None:
            continue

        # Regla identica: redundante, sin conflicto.
        if existing_rule.strip() == new_rule.strip():
            continue

        # Regla distinta: clasificar con LLM.
        concept_label = _get_concept_label(concept_uri)
        concept_id    = concept_uri.split("#")[-1]

        logger.info(
            "[conflict-resolver] conflicto detectado en <%s>: existente='%s' nueva='%s'",
            concept_uri, existing_rule, new_rule,
        )

        try:
            llm_result = _classify_conflict_with_llm(
                concept_label=concept_label,
                rule_existing=existing_rule,
                rule_new=new_rule,
            )
        except Exception as exc:
            logger.error("[conflict-resolver] LLM fallo para %s: %s", concept_uri, exc)
            llm_result = {
                "decision":  "conflict",
                "rationale": f"El LLM no pudo clasificar el conflicto: {exc}",
                "merged":    new_rule,
            }

        conflicts.append({
            "conflict_id":    f"{concept_id}_sqlRule",
            "concept_uri":    concept_uri,
            "concept_label":  concept_label,
            "rule_existing":  existing_rule,
            "rule_new":       new_rule,
            "llm_decision":   llm_result.get("decision", "conflict"),
            "llm_rationale":  llm_result.get("rationale", ""),
            "llm_merged":     llm_result.get("merged", new_rule),
            "user_decision":  None,   # pendiente de confirmacion del usuario
            "user_rule":      None,
            "resolved":       False,
        })

    save_conflicts(conflicts)
    return conflicts


def all_resolved(conflicts: list[dict]) -> bool:
    """True si todos los conflictos tienen una decision del usuario."""
    return all(c.get("resolved", False) for c in conflicts)


def apply_resolutions(conflicts: list[dict], new_turtle: str) -> str:
    """
    Aplica las decisiones del usuario al nuevo Turtle antes de publicar.

    Para cada conflicto resuelto, reemplaza la regla en el Turtle final
    segun la decision:
    - "accept_new"      : usar rule_new (ya esta en el turtle, no hay que tocar)
    - "keep_existing"   : reemplazar la regla en el turtle por rule_existing
    - "use_merged"      : reemplazar la regla en el turtle por llm_merged
    - "edit"            : reemplazar la regla en el turtle por user_rule

    Retorna el Turtle modificado listo para publicar.
    """
    result_turtle = new_turtle

    for conflict in conflicts:
        decision   = conflict.get("user_decision")
        rule_new   = conflict.get("rule_new", "")

        if decision == "accept_new":
            # La regla nueva ya esta en el turtle — no tocar.
            pass
        elif decision == "keep_existing":
            rule_final = conflict["rule_existing"]
            result_turtle = result_turtle.replace(
                _escape_ttl_value(rule_new),
                _escape_ttl_value(rule_final),
            )
        elif decision == "use_merged":
            rule_final = conflict["llm_merged"]
            result_turtle = result_turtle.replace(
                _escape_ttl_value(rule_new),
                _escape_ttl_value(rule_final),
            )
        elif decision == "edit":
            rule_final = conflict.get("user_rule") or rule_new
            result_turtle = result_turtle.replace(
                _escape_ttl_value(rule_new),
                _escape_ttl_value(rule_final),
            )

    return result_turtle


def _escape_ttl_value(value: str) -> str:
    """
    Devuelve el valor tal como aparece dentro de las comillas en Turtle.
    ttl_literal() escapa backslashes y comillas dobles.
    """
    value = value.replace("\\", "\\\\")
    value = value.replace('"', '\\"')
    value = value.replace("\n", " ")
    return value
