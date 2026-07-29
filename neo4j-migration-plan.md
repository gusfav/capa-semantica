# Plan: Migración del Graph Store a Neo4j (Cypher nativo)

## Resumen

Migrar la base de grafos del proyecto desde Oxigraph/RDFLib (archivos `.ttl` locales) a Neo4j Desktop
usando **Cypher nativo** — sin neosemantics (n10s).

La arquitectura actual ya tiene un patrón de adaptadores (`GraphStoreAdapter`) que hace esta migración
quirúrgica: se crea un nuevo `Neo4jAdapter` sin tocar la lógica de negocio.

**Enfoque de migración:**
- Los archivos `.ttl` se siguen generando igual (no cambia `rdf_builder.py` ni `mapping_hypothesis_builder.py`)
- El `Neo4jAdapter` usa `rdflib` (ya es dependencia) para parsear el Turtle y convierte cada triple a nodos/relaciones Cypher
- Las 4 queries SPARQL en `semantic_graph.py` se reemplazan por Cypher equivalente
- El método `query_sparql()` del adaptador ejecuta Cypher (el nombre se mantiene por compatibilidad de interfaz, o se renombra a `query()`)

**Alcance:**
- Crear `src/adapters/neo4j_adapter.py`
- Modificar `src/graph_store.py` — registrar adaptador y cambiar store activo
- Modificar `src/semantic_graph.py` — reemplazar 4 queries SPARQL por Cypher
- Agregar credenciales Neo4j en `src/.env`
- Agregar dependencia `neo4j` al proyecto
- Eliminar `semantic/oxigraph_store/`

**NO se toca:**
- `src/rdf_builder.py`
- `src/mapping_hypothesis_builder.py`
- `app.py`
- `src/graph_interface.py`
- Archivos `.ttl` en `semantic/` (se conservan como backup/fuente de reimportación)

---

## Modelo de datos en Neo4j

Los triples RDF se mapean al modelo de grafos de Neo4j así:

| RDF | Neo4j |
|-----|-------|
| `?s a ex:StandardBusinessConcept` | Nodo con label `:StandardBusinessConcept`, propiedad `uri` |
| `?s a ex:BusinessTerm` | Nodo con label `:BusinessTerm`, propiedad `uri` |
| `?s rdfs:label "deuda"` | Propiedad `label: "deuda"` en el nodo |
| `?s ex:businessDefinition "..."` | Propiedad `businessDefinition: "..."` en el nodo |
| `?s ex:sqlRule "..."` | Propiedad `sqlRule: "..."` en el nodo (o lista de valores) |
| `?s ex:synonymOf ?concept` | Relación `(:BusinessTerm)-[:SYNONYM_OF]->(:StandardBusinessConcept)` |

---

## Conversión de Queries

| Query SPARQL actual | Cypher equivalente | Archivo / Línea |
|---|---|---|
| Conceptos estándar con label y definición | `MATCH (c:StandardBusinessConcept) RETURN c.uri AS concept, c.label AS label, c.businessDefinition AS definition` | `semantic_graph.py` línea 91 |
| Sinónimos de un concepto | `MATCH (t:BusinessTerm)-[:SYNONYM_OF]->(c:StandardBusinessConcept {uri: $uri}) RETURN t.label AS termLabel` | `semantic_graph.py` línea 124 |
| Reglas SQL de un concepto | `MATCH (c:StandardBusinessConcept {uri: $uri}) WHERE c.sqlRule IS NOT NULL RETURN DISTINCT c.sqlRule AS sqlRule` | `semantic_graph.py` línea 141 |
| Probe bootstrap (¿hay datos?) | `MATCH (c:StandardBusinessConcept) RETURN c LIMIT 1` | `semantic_graph.py` línea 268 |

---

## Sub-Tareas

---

### Sub-Tarea 1 — Configurar variables de entorno para Neo4j

**Intent**
Agregar las credenciales de Neo4j al archivo `.env` del proyecto.

**Expected Outcomes**
- El archivo `src/.env` contiene las variables `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`
- La URI usa el protocolo Bolt (`bolt://localhost:7687`) — el protocolo de conexión del driver Python
  (la URL `http://localhost:7474/browser/` es la UI web, no el endpoint de conexión programática)

**Todo List**
1. Agregar al archivo `src/.env`:
   ```
   NEO4J_URI=bolt://localhost:7687
   NEO4J_USER=neo4j
   NEO4J_PASSWORD=Gusta1976!
   ```

**Relevant Context**
- Archivo existente: `src/.env` (ya existe, está en `.gitignore`)
- El driver Python de Neo4j usa Bolt (puerto 7687), no HTTP (puerto 7474)

**Status:** `[ ] pending`

---

### Sub-Tarea 2 — Instalar dependencia `neo4j`

**Intent**
Agregar el driver oficial Python de Neo4j al proyecto.

**Expected Outcomes**
- `neo4j` aparece en el archivo de dependencias del proyecto
- El paquete es importable en el entorno virtual existente

**Todo List**
1. Localizar el archivo de dependencias del proyecto (`requirements.txt` o `pyproject.toml`)
2. Agregar `neo4j` a ese archivo
3. Instalar con `pip install neo4j` en el `.venv`

**Relevant Context**
- El proyecto usa un `.venv` en la raíz
- El paquete correcto se llama `neo4j` (no `neo4j-driver`, que es el nombre antiguo)
- `rdflib` ya es dependencia del proyecto — se usará en el adaptador para parsear Turtle

**Status:** `[ ] pending`

---

### Sub-Tarea 3 — Crear `Neo4jAdapter`

**Intent**
Crear `src/adapters/neo4j_adapter.py` implementando los 6 métodos de `GraphStoreAdapter`.
El adaptador parsea Turtle con `rdflib` y escribe/lee desde Neo4j con Cypher nativo.

**Expected Outcomes**
- `src/adapters/neo4j_adapter.py` existe e implementa `GraphStoreAdapter`
- Credenciales leídas desde variables de entorno `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`
- `ingest_turtle()`: parsea el Turtle con `rdflib`, convierte cada triple a `MERGE` Cypher,
  retorna `IngestReport` con conteo de ingested/skipped
- `query_sparql()`: recibe un string de query — en este adaptador ejecuta Cypher directamente
  (el parámetro se llama igual por compatibilidad de interfaz pero contiene Cypher)
- `remove_predicate()`: elimina relaciones o propiedades por nombre de predicado
- `node_exists()`: verifica existencia de nodo por URI
- `reset()`: `MATCH (n) DETACH DELETE n`
- `export_turtle()`: exporta nodos y relaciones del grafo como string Turtle usando `rdflib`

**Todo List**
1. Crear `src/adapters/neo4j_adapter.py`
2. En `__init__`: leer credenciales desde `os.environ`, crear driver Neo4j, verificar conexión
3. Implementar `ingest_turtle(turtle_str)`:
   - Parsear con `rdflib.Graph().parse(data=turtle_str, format="turtle")`
   - Para cada triple: mapear sujeto → nodo con label y `uri`, predicado → propiedad o relación
   - Usar `MERGE` para idempotencia (skip si ya existe)
   - Lógica de mapeo:
     - `rdf:type` → define el label del nodo (`:StandardBusinessConcept`, `:BusinessTerm`, etc.)
     - `rdfs:label`, `ex:businessDefinition`, `ex:sqlRule`, etc. → propiedades del nodo
     - `ex:synonymOf` → relación `[:SYNONYM_OF]`
   - Retornar `IngestReport` con conteos reales
4. Implementar `query_sparql(query_str)`: ejecutar Cypher y retornar `list[dict]`
5. Implementar `remove_predicate(predicate_uri)`:
   - Derivar nombre de relación o propiedad desde el URI del predicado
   - Para relaciones: `MATCH ()-[r:NOMBRE]->() DELETE r`
   - Para propiedades: `MATCH (n) WHERE n.nombre IS NOT NULL REMOVE n.nombre`
6. Implementar `node_exists(uri)`: `MATCH (n {uri: $uri}) RETURN count(n) > 0`
7. Implementar `reset()`: `MATCH (n) DETACH DELETE n`
8. Implementar `export_turtle()`: reconstruir Turtle desde nodos y relaciones Neo4j

**Relevant Context**
- Contrato a implementar: `src/graph_interface.py`
- Patrón de referencia: `src/adapters/oxigraph_adapter.py`
- Formato `IngestReport`: `src/graph_interface.py` líneas 21-34
- `rdflib` ya está disponible en el proyecto como dependencia
- Predicados usados en el proyecto: `ex:synonymOf`, `ex:sqlRule`, `ex:businessDefinition`,
  `ex:mapsConcept`, `ex:mapsToTable`, `ex:mapsToColumn`, `rdfs:label`

**Status:** `[ ] pending`

---

### Sub-Tarea 4 — Modificar `semantic_graph.py`: reemplazar SPARQL por Cypher

**Intent**
Reemplazar las 4 queries SPARQL en `semantic_graph.py` por sus equivalentes Cypher.
También actualizar el método `bootstrap_graph_store_if_empty()` para usar la probe Cypher.

**Expected Outcomes**
- `semantic_graph.py` no contiene referencias a SPARQL ni a `SPARQL_PREFIXES`
- Las 4 queries usan Cypher nativo
- Los resultados se procesan igual que antes (mismas keys en los dicts retornados)

**Todo List**
1. Reemplazar `concepts_query` (línea 91) por Cypher:
   ```cypher
   MATCH (c:StandardBusinessConcept)
   RETURN c.uri AS concept, c.label AS label, c.businessDefinition AS definition
   ```
2. Reemplazar `synonyms_query` (línea 124) por Cypher:
   ```cypher
   MATCH (t:BusinessTerm)-[:SYNONYM_OF]->(c:StandardBusinessConcept {uri: $uri})
   RETURN t.label AS termLabel
   ```
   Nota: el adaptador deberá soportar parámetros, o interpolar el URI en el string
3. Reemplazar `rules_query` (línea 141) por Cypher:
   ```cypher
   MATCH (c:StandardBusinessConcept {uri: $uri})
   WHERE c.sqlRule IS NOT NULL
   RETURN DISTINCT c.sqlRule AS sqlRule
   ```
4. Reemplazar la probe de bootstrap (línea 268) por Cypher:
   ```cypher
   MATCH (c:StandardBusinessConcept) RETURN c LIMIT 1
   ```
5. Eliminar `SPARQL_PREFIXES` (líneas 24-27) — ya no se usa

**Relevant Context**
- Archivo: `src/semantic_graph.py`
- Queries en líneas: 91-98, 124-130, 141-148, 267-269
- El resto de la función (`get_standard_concepts_with_terms`, `get_semantic_context`) no cambia

**Status:** `[ ] pending`

---

### Sub-Tarea 5 — Registrar `Neo4jAdapter` en `graph_store.py` y activarlo

**Intent**
Registrar el nuevo adaptador en `graph_store.py` y cambiar `ACTIVE_GRAPH_STORE` a `"neo4j"`.

**Expected Outcomes**
- `graph_store.py` importa y registra `Neo4jAdapter`
- `ACTIVE_GRAPH_STORE = "neo4j"`
- Si el driver no está instalado o Neo4j no responde, el fallback sigue siendo `"rdflib"` con warning

**Todo List**
1. En `_load_adapters()`, agregar bloque `try/except` para Neo4j:
   ```python
   try:
       from src.adapters.neo4j_adapter import Neo4jAdapter
       adapters["neo4j"] = Neo4jAdapter
   except (ImportError, Exception):
       logger.warning("[graph-store] Neo4j no disponible. ...")
   ```
2. Cambiar `ACTIVE_GRAPH_STORE = "neo4j"`

**Relevant Context**
- Archivo: `src/graph_store.py` líneas 39-68
- El patrón de registro/fallback ya existe para Oxigraph (líneas 52-61) — replicar ese patrón

**Status:** `[ ] pending`

---

### Sub-Tarea 6 — Eliminar Oxigraph store persistente

**Intent**
Con Neo4j activo, el store de Oxigraph en disco ya no es necesario.

**Expected Outcomes**
- El directorio `semantic/oxigraph_store/` es eliminado
- Los archivos `.ttl` en `semantic/` se conservan (sirven para reimportar si hace falta)

**Todo List**
1. Eliminar el directorio `semantic/oxigraph_store/` y su contenido

**Relevant Context**
- `GRAPH_STORE_DIR = Path("semantic/oxigraph_store")` en `src/adapters/oxigraph_adapter.py` línea 43

**Status:** `[ ] pending`

---

### Sub-Tarea 7 — Verificar bootstrap y flujo completo

**Intent**
Confirmar que la app arranca correctamente con Neo4j, los datos se ingresan y las queries
funcionan end-to-end.

**Expected Outcomes**
- La app arranca sin errores con `ACTIVE_GRAPH_STORE = "neo4j"`
- El bootstrap carga los `.ttl` existentes en Neo4j
- En Neo4j Browser, `MATCH (n) RETURN n` muestra el grafo correctamente
- Las queries de `get_standard_concepts_with_terms()` retornan datos correctos
- El flujo Text-to-SQL recupera contexto semántico correctamente

**Todo List**
1. Tener Neo4j Desktop corriendo con la base de datos activa
2. Arrancar la app con `streamlit run app.py`
3. Verificar logs de bootstrap — deben mostrar triples ingestados
4. En Neo4j Browser ejecutar `MATCH (n) RETURN n` para visualizar el grafo
5. Probar una consulta Text-to-SQL y verificar que el contexto semántico se recupera

**Relevant Context**
- Bootstrap en `src/semantic_graph.py` líneas 254-295
- Llamada al bootstrap en `app.py` línea 52

**Status:** `[ ] pending`

---

## Archivos Modificados

| Archivo | Tipo de cambio |
|---------|---------------|
| `src/.env` | Agregar `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` |
| `requirements.txt` | Agregar `neo4j` |
| `src/adapters/neo4j_adapter.py` | **Crear nuevo** |
| `src/graph_store.py` | Registrar `Neo4jAdapter`, cambiar `ACTIVE_GRAPH_STORE` |
| `src/semantic_graph.py` | Reemplazar 4 queries SPARQL por Cypher |
| `semantic/oxigraph_store/` | **Eliminar** |

## Archivos NO Tocados

- `src/rdf_builder.py`
- `src/mapping_hypothesis_builder.py`
- `app.py`
- `src/graph_interface.py`
- `src/adapters/oxigraph_adapter.py` (se deja como fallback disponible)
- `src/adapters/rdflib_adapter.py` (se deja como fallback disponible)
- Archivos `.ttl` en `semantic/` (se conservan)
