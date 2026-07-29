"""
adapters/neo4j_adapter.py

Implementacion de GraphStoreAdapter usando Neo4j con Cypher nativo.

Estrategia de mapeo RDF → Neo4j:
- rdf:type            → label del nodo  (ej. :StandardBusinessConcept, :BusinessTerm)
- rdfs:label          → propiedad label
- ex:businessDefinition, ex:sqlRule, ex:isStandard, etc. → propiedades del nodo
- ex:synonymOf        → relacion [:SYNONYM_OF]
- ex:mapsConcept      → relacion [:MAPS_CONCEPT]
- ex:mapsToTable      → relacion [:MAPS_TO_TABLE]
- ex:mapsToColumn     → relacion [:MAPS_TO_COLUMN]

Todos los nodos tienen la propiedad `uri` como identificador unico.
Se usa MERGE para idempotencia: ingerir dos veces el mismo Turtle
produce el mismo resultado (skipped en el segundo intento).

Credenciales leidas desde variables de entorno:
  NEO4J_URI      — bolt://localhost:7687
  NEO4J_USER     — neo4j
  NEO4J_PASSWORD — <password>

Configuradas en src/.env (cargadas por python-dotenv al arrancar la app).
"""

import logging
import os
from pathlib import Path

from rdflib import Graph as RDFGraph, URIRef, Literal, BNode
from rdflib.namespace import RDF, RDFS

from src.graph_interface import GraphStoreAdapter

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes de mapeo
# ---------------------------------------------------------------------------

EX = "http://example.com/semantic-layer#"

# Predicados que se convierten en relaciones Neo4j en vez de propiedades
RELATION_PREDICATES: dict[str, str] = {
    f"{EX}synonymOf":   "SYNONYM_OF",
    f"{EX}mapsConcept": "MAPS_CONCEPT",
    f"{EX}mapsToTable": "MAPS_TO_TABLE",
    f"{EX}mapsToColumn": "MAPS_TO_COLUMN",
}

# Predicados que definen el label del nodo (rdf:type)
RDF_TYPE = str(RDF.type)

# Prefijo del namespace — se elimina para obtener el nombre corto del label
KNOWN_NAMESPACES = [EX, str(RDFS), str(RDF)]


def _local_name(uri: str) -> str:
    """Extrae el nombre local de un URI (parte despues de # o ultimo /)."""
    if "#" in uri:
        return uri.split("#")[-1]
    return uri.rstrip("/").split("/")[-1]


def _predicate_to_property(predicate_uri: str) -> str:
    """
    Convierte un URI de predicado al nombre de propiedad Neo4j.

    ex:businessDefinition -> businessDefinition
    rdfs:label            -> label
    """
    return _local_name(predicate_uri)


# ---------------------------------------------------------------------------
# Adaptador
# ---------------------------------------------------------------------------

class Neo4jAdapter(GraphStoreAdapter):
    """
    Adaptador Neo4j con Cypher nativo.

    Parsea Turtle con rdflib y escribe/lee desde Neo4j via el driver oficial.
    Las queries que recibe query_sparql() deben ser Cypher (no SPARQL).
    """

    def __init__(self):
        from neo4j import GraphDatabase

        # Cargar .env si python-dotenv esta disponible
        try:
            from dotenv import load_dotenv
            env_path = Path(__file__).parent.parent / ".env"
            load_dotenv(dotenv_path=env_path, override=False)
        except ImportError:
            pass

        uri      = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
        user     = os.environ.get("NEO4J_USER", "neo4j")
        password = os.environ.get("NEO4J_PASSWORD", "")

        self._driver = GraphDatabase.driver(uri, auth=(user, password))

        # Verificar conexion
        try:
            self._driver.verify_connectivity()
            logger.info("[graph-store/neo4j] conexion establecida con %s", uri)
        except Exception as exc:
            logger.error(
                "[graph-store/neo4j] no se pudo conectar a Neo4j en %s: %s",
                uri, exc,
            )
            raise

        # Crear constraint de unicidad en uri para performance de MERGE
        self._ensure_constraints()

    def _ensure_constraints(self) -> None:
        """Crea constraints de unicidad en uri si no existen."""
        labels = ["Resource", "StandardBusinessConcept", "BusinessTerm"]
        with self._driver.session() as session:
            for label in labels:
                try:
                    session.run(
                        f"CREATE CONSTRAINT IF NOT EXISTS "
                        f"FOR (n:{label}) REQUIRE n.uri IS UNIQUE"
                    )
                except Exception as exc:
                    # Neo4j Community no soporta multiples constraints — ignorar
                    logger.debug(
                        "[graph-store/neo4j] constraint en %s omitido: %s",
                        label, exc,
                    )

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Elimina todos los nodos y relaciones del grafo."""
        with self._driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n")
        logger.info("[graph-store/neo4j] grafo reseteado (todos los nodos eliminados).")

    # ------------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------------

    def ingest_turtle(self, turtle_str: str) -> dict:
        """
        Parsea el Turtle con rdflib y escribe cada triple en Neo4j via MERGE.

        Logica de mapeo:
        - rdf:type          → label del nodo
        - predicado literal → propiedad del nodo
        - predicado relacion → relacion entre nodos

        Usa MERGE para idempotencia. Retorna IngestReport con conteos.
        """
        try:
            g = RDFGraph()
            g.parse(data=turtle_str, format="turtle")
        except Exception as exc:
            logger.error("[graph-store/neo4j] error parseando Turtle: %s", exc)
            raise

        ingested = 0
        skipped  = 0
        triple_logs = []

        with self._driver.session() as session:
            for subject, predicate, obj in g:
                s_str = str(subject)
                p_str = str(predicate)
                o_str = str(obj)

                # Ignorar BNodes — Neo4j no tiene concepto de blank node
                if isinstance(subject, BNode):
                    continue

                # --- rdf:type → asignar label al nodo ---
                if p_str == RDF_TYPE and isinstance(obj, URIRef):
                    label = _local_name(o_str)
                    result = session.run(
                        f"MERGE (n:Resource {{uri: $uri}}) "
                        f"ON CREATE SET n:{label} "
                        f"ON MATCH SET n:{label} "
                        f"RETURN n.uri AS uri, "
                        f"       (NOT EXISTS {{ MATCH (x:Resource {{uri: $uri}}) WHERE x:{label} RETURN x }}) AS is_new",
                        uri=s_str,
                    )
                    record = result.single()
                    # Verificar si el label ya existia en el nodo
                    already = _node_has_label(session, s_str, label)
                    # Como usamos MERGE la primera vez creamos, las demas skipeamos
                    # Aproximacion: si el nodo existia antes del MERGE → skipped
                    status, was_new = _merge_type(session, s_str, label)

                elif p_str in RELATION_PREDICATES and isinstance(obj, URIRef):
                    # --- predicado relacion → crear relacion entre nodos ---
                    rel_type = RELATION_PREDICATES[p_str]
                    status, was_new = _merge_relation(session, s_str, o_str, rel_type)

                elif isinstance(obj, Literal):
                    # --- predicado literal → propiedad del nodo ---
                    prop_name = _predicate_to_property(p_str)
                    status, was_new = _merge_property(session, s_str, prop_name, o_str)

                else:
                    # URIRef objeto no mapeado como relacion → propiedad con el URI
                    prop_name = _predicate_to_property(p_str)
                    status, was_new = _merge_property(session, s_str, prop_name, o_str)

                if was_new:
                    ingested += 1
                else:
                    skipped += 1

                rationale = (
                    f"Triple {'nuevo ingerido' if was_new else 'ya existia — omitido'} — "
                    f"s='{s_str}', p='{p_str}', o='{o_str}'."
                )

                triple_logs.append({
                    "subject":   s_str,
                    "predicate": p_str,
                    "object":    o_str,
                    "status":    status,
                    "rationale": rationale,
                })

                log_fn = logger.info if was_new else logger.debug
                log_fn(
                    "[graph-ingest] %s | s=%-60s | p=%-50s | o=%s",
                    status.upper(), s_str, p_str, o_str,
                )

        logger.info(
            "[graph-ingest] summary — ingested: %d  skipped: %d  total: %d",
            ingested, skipped, ingested + skipped,
        )

        return {
            "ingested": ingested,
            "skipped":  skipped,
            "triples":  triple_logs,
        }

    def remove_nodes_by_label(self, label: str) -> int:
        """
        Borra todos los nodos con el label dado y sus relaciones.
        Retorna la cantidad de nodos eliminados.
        """
        with self._driver.session() as session:
            result = session.run(
                f"MATCH (n:{label}) DETACH DELETE n RETURN count(n) AS cnt"
            )
            record = result.single()
            count = record["cnt"] if record else 0
        logger.info(
            "[graph-store/neo4j] remove_nodes_by_label :%s — %d nodos eliminados",
            label, count,
        )
        return count

    def remove_predicate(self, predicate_uri: str) -> int:
        """
        Elimina relaciones o propiedades asociadas al predicado dado.

        Si el predicado es una relacion conocida (ej. ex:synonymOf) elimina
        esas relaciones. Si es una propiedad (ej. ex:sqlRule) la remueve
        de todos los nodos que la tengan.
        """
        count = 0
        with self._driver.session() as session:
            if predicate_uri in RELATION_PREDICATES:
                rel_type = RELATION_PREDICATES[predicate_uri]
                result = session.run(
                    f"MATCH ()-[r:{rel_type}]->() DELETE r RETURN count(r) AS cnt"
                )
                record = result.single()
                count = record["cnt"] if record else 0
            else:
                prop_name = _predicate_to_property(predicate_uri)
                result = session.run(
                    "MATCH (n) WHERE n[$prop] IS NOT NULL "
                    "WITH n, n[$prop] AS val REMOVE n[$prop] "
                    "RETURN count(n) AS cnt",
                    prop=prop_name,
                )
                record = result.single()
                count = record["cnt"] if record else 0

        logger.info(
            "[graph-store/neo4j] remove_predicate <%s> — %d elementos eliminados",
            predicate_uri, count,
        )
        return count

    # ------------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------------

    def node_exists(self, uri: str) -> bool:
        """True si existe un nodo con ese uri en el grafo."""
        with self._driver.session() as session:
            result = session.run(
                "MATCH (n {uri: $uri}) RETURN count(n) > 0 AS exists",
                uri=uri,
            )
            record = result.single()
            return bool(record["exists"]) if record else False

    def query_sparql(self, query_str: str) -> list[dict]:
        """
        Ejecuta una query Cypher y retorna lista de dicts clave -> valor str.

        El nombre del metodo se mantiene por compatibilidad con GraphStoreAdapter,
        pero en este adaptador el parametro es Cypher, no SPARQL.
        """
        with self._driver.session() as session:
            result = session.run(query_str)
            output = []
            for record in result:
                row = {}
                for key in record.keys():
                    val = record[key]
                    if val is not None:
                        row[key] = str(val) if not isinstance(val, str) else val
                output.append(row)
            return output

    def export_turtle(self) -> str:
        """
        Exporta el grafo Neo4j como string Turtle reconstruyendo los triples.

        Reconstruye:
        - rdf:type desde los labels de cada nodo
        - propiedades del nodo como literales
        - relaciones como triples de objeto
        """
        from rdflib import Graph as RDFGraph, URIRef, Literal
        from rdflib.namespace import RDF, RDFS

        g = RDFGraph()
        g.bind("ex", EX)
        g.bind("rdfs", RDFS)

        EX_NS = URIRef(EX)

        with self._driver.session() as session:
            # Nodos y sus propiedades
            nodes_result = session.run("MATCH (n) RETURN n, labels(n) AS lbls")
            for record in nodes_result:
                node = record["n"]
                labels = record["lbls"]
                uri = node.get("uri")
                if not uri:
                    continue
                subject = URIRef(uri)

                for lbl in labels:
                    if lbl == "Resource":
                        continue
                    g.add((subject, RDF.type, URIRef(f"{EX}{lbl}")))

                for prop, val in node.items():
                    if prop == "uri":
                        continue
                    if prop == "label":
                        g.add((subject, RDFS.label, Literal(val)))
                    else:
                        g.add((subject, URIRef(f"{EX}{prop}"), Literal(val)))

            # Relaciones
            rels_result = session.run(
                "MATCH (a)-[r]->(b) "
                "WHERE a.uri IS NOT NULL AND b.uri IS NOT NULL "
                "RETURN a.uri AS s, type(r) AS rel, b.uri AS o"
            )
            rel_to_uri = {v: k for k, v in RELATION_PREDICATES.items()}
            for record in rels_result:
                s = URIRef(record["s"])
                rel_name = record["rel"]
                o = URIRef(record["o"])
                predicate_uri = rel_to_uri.get(rel_name, f"{EX}{rel_name}")
                g.add((s, URIRef(predicate_uri), o))

        return g.serialize(format="turtle")


# ---------------------------------------------------------------------------
# Helpers internos (fuera de la clase para legibilidad)
# ---------------------------------------------------------------------------

def _node_has_label(session, uri: str, label: str) -> bool:
    """Verifica si un nodo con ese uri ya tiene ese label."""
    result = session.run(
        f"MATCH (n:{label} {{uri: $uri}}) RETURN count(n) > 0 AS exists",
        uri=uri,
    )
    record = result.single()
    return bool(record["exists"]) if record else False


def _merge_type(session, uri: str, label: str) -> tuple[str, bool]:
    """
    MERGE nodo con uri y agrega label.
    Retorna (status, was_new) donde was_new=True si el label es nuevo.
    """
    # Verificar si ya existia con ese label antes del MERGE
    already = _node_has_label(session, uri, label)
    session.run(
        f"MERGE (n:Resource {{uri: $uri}}) SET n:{label}",
        uri=uri,
    )
    was_new = not already
    return ("ingested" if was_new else "skipped", was_new)


def _merge_relation(session, s_uri: str, o_uri: str, rel_type: str) -> tuple[str, bool]:
    """
    MERGE relacion entre dos nodos por URI.
    Retorna (status, was_new).
    Usa MATCH con label Resource e indice en uri para evitar producto cartesiano.
    """
    result = session.run(
        f"MATCH (a:Resource {{uri: $s}}) "
        f"MATCH (b:Resource {{uri: $o}}) "
        f"MERGE (a)-[r:{rel_type}]->(b) "
        f"ON CREATE SET r._created = true "
        f"ON MATCH  SET r._created = false "
        f"RETURN r._created AS is_new",
        s=s_uri, o=o_uri,
    )
    record = result.single()
    was_new = bool(record["is_new"]) if record else False
    # Limpiar propiedad temporal
    session.run(
        f"MATCH ()-[r:{rel_type}]->() REMOVE r._created"
    )
    return ("ingested" if was_new else "skipped", was_new)


def _merge_property(session, uri: str, prop: str, value: str) -> tuple[str, bool]:
    """
    Setea una propiedad en el nodo identificado por uri.
    Si ya tenia el mismo valor → skipped. Si es nuevo o distinto → ingested.
    """
    result = session.run(
        "MATCH (n {uri: $uri}) RETURN n[$prop] AS current_val",
        uri=uri, prop=prop,
    )
    record = result.single()
    current = record["current_val"] if record else None

    if current == value:
        return ("skipped", False)

    session.run(
        "MERGE (n:Resource {uri: $uri}) SET n[$prop] = $val",
        uri=uri, prop=prop, val=value,
    )
    return ("ingested", True)
