# Semantic Layer Demo — Contexto del proyecto

> **Propósito de este archivo:** es el punto de entrada para iniciar conversaciones con un asistente IA. Resume todo lo desarrollado hasta ahora: arquitectura, flujo gobernado, módulos, archivos generados y próximos pasos.

---

## 1. Qué es este proyecto

Demo local de **capa semántica aplicada a Text-to-SQL**. El objetivo es demostrar el valor de enriquecer un agente generador de SQL con conocimiento de negocio estructurado en un grafo RDF, en comparación con un agente que solo accede a metadata técnica del DWH.

**Stack:**
- Interfaz: **Streamlit**
- DWH local: **DuckDB**
- Grafo RDF: **RDFLib** + archivos `.ttl` (Turtle)
- LLM: **ChatOpenAI** (`gpt-4o-mini`, temperatura 0)
- Orquestación: **LangChain**
- Extracción de documentos: **python-docx**

---

## 2. Concepto central

| Modo | Qué usa el agente | Resultado |
|---|---|---|
| Baseline | Solo DDL / metadata técnica | SQL ambiguo o incorrecto |
| Semántico | Metadata técnica + grafo semántico publicado | SQL que respeta reglas de negocio exactas |

**Pregunta de prueba validada:**
> "Cual es la morosidad de clientes residenciales activos?"

**SQL semántico esperado:**
```sql
SELECT SUM(i.amount) AS morosidad
FROM customers c
JOIN invoices i ON c.customer_id = i.customer_id
WHERE c.customer_type = 'RESIDENTIAL'
  AND c.status = 'ACTIVE'
  AND i.status = 'UNPAID'
  AND i.due_date < CURRENT_DATE
  AND i.payment_plan_flag = false;
```
Resultado esperado con datos de ejemplo: **10000**.

---

## 3. Arquitectura de capas

```
Usuario de negocio
      |
  Streamlit (app.py)
      |
  ┌───────────────────────────────────────────────────────┐
  │ Capa de preparación                                   │
  │  DuckDB ← CSV (data/)         → technical_profile.json│
  │  DuckDB info_schema           → technical_graph.ttl   │
  │  Word (business_glossary.docx)→ business_graph.ttl    │
  │                               → business_terms_review │
  └───────────────────────────────────────────────────────┘
      |
  ┌───────────────────────────────────────────────────────┐
  │ Capa de gobierno (humano en el loop)                  │
  │  Revisar qué términos son conceptos estándar          │
  │  Proponer mappings técnicos candidatos (LLM)          │
  │  Aprobar / editar / rechazar mappings                 │
  │  Publicar → published_semantic_graph.ttl              │
  └───────────────────────────────────────────────────────┘
      |
  ┌───────────────────────────────────────────────────────┐
  │ Capa de ejecución                                     │
  │  Agente Text-to-SQL                                   │
  │  Baseline: metadata técnica → SQL                     │
  │  Semántico: metadata + grafo publicado → SQL          │
  └───────────────────────────────────────────────────────┘
```

---

## 4. Flujo gobernado (8 pasos)

El flujo es lineal y gobernado: cada paso depende del anterior. Todo se ejecuta desde la UI de Streamlit.

```
Paso 1 → Cargar CSVs en DuckDB (automático al subir archivos)
         Al seleccionar archivos en el file_uploader se carga cada CSV
         inmediatamente como tabla nueva. Si la tabla ya existe, se avisa
         sin sobreescribir. Se regenera technical_profile.json en cada carga.

Paso 2 → Generar grafo técnico
         Lee information_schema de DuckDB → genera technical_graph.ttl

Paso 3 → Leer Word y generar business graph puro
         LLM extrae términos → propone conceptos estándar
         Genera business_terms_review.json + business_graph.ttl (sin mappings)
         Muestra métricas: títulos, secciones, chunks, términos, estándares, sinónimos

Paso 4 → Revisar conceptos estándar (humano)
         El usuario confirma/edita qué término es estándar y cuáles son sinónimos
         Guarda business_terms_review.json + regenera business_graph.ttl

Paso 5 → Generar hipótesis de mappings técnicos
         LLM propone mapping: concepto estándar → tabla/columna/regla SQL
         Genera mapping_hypotheses.json con estado "candidate"

Paso 6 → Revisar y aprobar mappings (humano)
         El usuario aprueba/edita/rechaza cada mapping
         Guarda mapping_hypotheses.json

Paso 7 → Publicar grafo semántico aprobado
         Combina business_graph.ttl + solo mappings aprobados
         Genera published_semantic_graph.ttl

Paso 8 → Ejecutar pregunta Text-to-SQL
         Modo baseline: usa solo metadata técnica
         Modo semántico: usa published_semantic_graph.ttl
         Muestra SQL, resultado y subgrafo Mermaid de trazabilidad
```

---

## 5. Estructura de carpetas

```
semantic-layer-demo/
├── app.py                             # UI Streamlit (flujo gobernado completo)
├── requirements.txt
├── CONTEXT.md                         # este archivo
├── .env                               # OPENAI_API_KEY
│
├── data/
│   ├── customers.csv                  # input
│   ├── invoices.csv                   # input
│   └── demo.duckdb                    # generado
│
├── docs/
│   └── business_glossary.docx         # glosario fuente de negocio
│
├── semantic/
│   ├── ontology.ttl                   # ontología fija (no se toca)
│   ├── technical_graph.ttl            # generado desde DuckDB
│   ├── technical_profile.json         # generado: profiling con LLM
│   ├── business_graph.ttl             # generado: negocio puro, sin mappings
│   ├── business_terms_review.json     # editable por usuario
│   ├── mapping_hypotheses.json        # editable por usuario
│   ├── published_semantic_graph.ttl   # generado: grafo final del agente
│   └── oxigraph_store/               # generado: store persistente de Oxigraph
│
└── src/
    ├── __init__.py
    ├── db_interface.py                # ABC: contrato que todo adaptador DB debe cumplir
    ├── database.py                    # factory + singleton DB: único punto de acceso
    ├── db.py                          # thin wrapper de compatibilidad (delega a database.py)
    ├── graph_interface.py             # ABC: contrato que todo graph store debe cumplir
    ├── graph_store.py                 # factory + singleton grafo: único punto de acceso
    ├── adapters/
    │   ├── __init__.py
    │   ├── duckdb_adapter.py          # implementación DuckDB de DatabaseAdapter
    │   ├── oxigraph_adapter.py        # implementación Oxigraph de GraphStoreAdapter
    │   └── rdflib_adapter.py          # fallback in-memory de GraphStoreAdapter
    ├── metadata_profiler.py
    ├── technical_graph_builder.py
    ├── rdf_utils.py
    ├── doc_reader.py
    ├── rdf_builder.py
    ├── mapping_hypothesis_builder.py
    ├── semantic_graph.py
    ├── prompts.py
    └── agent.py
```

---

## 6. Módulos Python — descripción actualizada

### `app.py`
Interfaz Streamlit. Centraliza los 8 pasos del flujo gobernado. Incluye:
- Sidebar con botones de **Reset semántico** y **Reset completo**
- Expander de **estado general de assets** (muestra qué archivos existen)
- Sección de inspección de cada archivo generado
- UI de edición de conceptos estándar (`data_editor`)
- UI de edición y aprobación de mappings (`data_editor`)

---

### `src/db_interface.py`
ABC (`DatabaseAdapter`) que define el contrato que todo motor de base de datos debe implementar:
- `reset()`: elimina la DB persistida sin tocar archivos fuente.
- `load_csv(csv_path)`: carga un CSV como tabla nueva. No sobreescribe si ya existe.
- `load_all_csvs(data_dir)`: carga todos los CSV con `CREATE OR REPLACE`. Retorna el `technical_profile`.
- `get_schema_metadata()`: devuelve metadata técnica enriquecida de todas las tablas.
- `run_sql(sql)`: ejecuta SQL y retorna un pandas DataFrame.

---

### `src/database.py`
Factory + singleton. **Único punto de acceso** a la capa de base de datos.
- `get_db() → DatabaseAdapter`: retorna la instancia del adaptador activo.
- `ACTIVE_ADAPTER = "duckdb"`: cambiar esta línea para usar otro motor.

---

### `src/adapters/duckdb_adapter.py`
Implementación de `DatabaseAdapter` para DuckDB. `import duckdb` solo en este archivo.

---

### `src/db.py`
Thin wrapper de compatibilidad. Delega todas las llamadas a `get_db()`.

---

### `src/graph_interface.py` *(nuevo)*
ABC (`GraphStoreAdapter`) que define el contrato que todo triple store debe implementar:
- `reset()`: vacía el store.
- `ingest_turtle(turtle_str) → IngestReport`: parsea Turtle e ingiere triple a triple. Por cada triple loguea status (`ingested` | `skipped`) y racional. Retorna `{ingested, skipped, triples: [{subject, predicate, object, status, rationale}]}`.
- `node_exists(uri) → bool`: True si el URI tiene al menos un triple como sujeto.
- `query_sparql(sparql_str) → list[dict]`: ejecuta SPARQL SELECT.
- `export_turtle() → str`: serializa el store a Turtle.

---

### `src/graph_store.py` *(nuevo)*
Factory + singleton. **Único punto de acceso** a la capa de grafos.
- `get_graph_store() → GraphStoreAdapter`: retorna la instancia del store activo.
- `ACTIVE_GRAPH_STORE = "oxigraph"`: cambiar para usar otro store.
- Fallback automático a `"rdflib"` si `pyoxigraph` no está instalado.

---

### `src/adapters/oxigraph_adapter.py` *(nuevo)*
Implementación de `GraphStoreAdapter` para Oxigraph. **Todo lo Oxigraph-específico vive aquí:**
- `import pyoxigraph` — solo en este archivo.
- Store persistente en `semantic/oxigraph_store/` (directorio en disco).
- Admite `store_path=None` para store in-memory (tests).
- Ingestión triple a triple con comparación `quads_for_pattern` para skip exacto.
- `export_turtle()` usa rdflib como serializador (la API de Oxigraph no exporta Turtle directo).

---

### `src/adapters/rdflib_adapter.py` *(nuevo)*
Implementación in-memory de `GraphStoreAdapter` usando RDFLib.
Fallback cuando Oxigraph no está disponible. No persiste en disco.

---

### `src/metadata_profiler.py`
Genera el perfil técnico exploratorio sobre las tablas de DuckDB:
- Por columna: `null_count`, `distinct_count`, `sample_values`, `min_value`, `max_value`
- Llama al LLM para proponer `comment`, `data_quality_note` y `semantic_hint` por columna
- Tiene fallback sin LLM si la API key no está disponible
- Persiste en `semantic/technical_profile.json`
- **Importante:** produce metadata técnica inferida, no definiciones de negocio

---

### `src/technical_graph_builder.py`
Lee `information_schema` de DuckDB y genera `semantic/technical_graph.ttl` con nodos `ex:Table` y `ex:Column`, sin acoplarse a tablas específicas.

---

### `src/rdf_utils.py`
Funciones auxiliares:
- `sanitize_id(value)`: normaliza strings para URIs RDF
- `table_resource(table_name)`: genera `Table_<nombre>`
- `column_resource(table_name, column_name)`: genera `Column_<tabla>_<columna>`

---

### `src/doc_reader.py`
Lee un archivo `.docx` y devuelve su texto plano (párrafos no vacíos).

---

### `src/rdf_builder.py`
**Ya no hace mappings técnicos directamente.** Separación de responsabilidades:

1. `parse_docx_sections(doc_path)`: parsea el Word en secciones por Heading 1/2/3.
2. `chunk_section(section, max_chars, overlap)`: chunks de `MAX_CHUNK_CHARS=5000` con `OVERLAP_CHARS=500`.
3. `build_chunks(doc_path)`: combina parse + chunk.
4. `format_chunk_for_prompt(chunk)`: arma el texto con header para el LLM.
5. `merge_extracted_terms(all_terms)`: fusiona y deduplica por `standard_label`.
6. `extract_business_terms_from_document(document_text)`: LLM extrae términos. No produce SQL ni columnas.
7. `normalize_review_items()`: normaliza a estructura editable.
8. `save_standard_review()` / `load_standard_review()`: persiste `business_terms_review.json`.
9. `get_approved_standard_concepts()`: devuelve conceptos con `is_standard=True`.
10. `review_items_to_business_turtle()`: genera Turtle con nodos `StandardBusinessConcept` y `BusinessTerm`.
11. `build_business_graph_from_docx(doc_path=None)`: función principal. Retorna `(review_items, turtle, doc_stats, ingest_report)`. Ingiere en el graph store automáticamente.
12. `build_business_graph_from_review()`: regenera y reingiere. Retorna `(items, turtle, ingest_report)`.
13. `_ingest_turtle_to_store(turtle, label)`: helper interno para ingerir y loguear.

**Funciones utilitarias expuestas:** `slugify()`, `ttl_literal()`

---

### `src/mapping_hypothesis_builder.py`
Responsable del gobierno de mappings técnicos:

1. `generate_mapping_hypotheses()`: LLM propone mappings `concepto_estándar → tabla/columna/valor/sql_rule`. Estado inicial: `"candidate"`.
2. `save_mapping_hypotheses()` / `load_mapping_hypotheses()`: persiste `mapping_hypotheses.json`.
3. `mapping_to_turtle()`: convierte un mapping aprobado a Turtle.
4. `publish_approved_semantic_graph()`: combina `business_graph.ttl` + mappings aprobados → escribe `.ttl` **e ingiere en el graph store**. Retorna `(published_turtle, ingest_report)`.

**Regla de gobierno:** El LLM propone. El usuario aprueba. Solo lo aprobado pasa al grafo publicado y al store.

---

### `src/semantic_graph.py`
Consulta el graph store (Oxigraph) via SPARQL para recuperar contexto para el agente.
Ya no carga `.ttl` en RAM con RDFLib en cada llamada.

- `get_standard_concepts_with_terms()`: SPARQL sobre `StandardBusinessConcept`, recupera label, definición, `sql_rules` y sinónimos.
- `get_semantic_context(question)`: matching pregunta → términos → conceptos estándar → reglas SQL.
- `build_mermaid_subgraph()`: diagrama Mermaid: pregunta → términos → concepto → regla SQL.
- `bootstrap_graph_store_if_empty()`: al arrancar la app, si el store está vacío pero existen `.ttl`, los ingiere automáticamente. Se llama en `app.py` al inicio.

**Matching:** determinístico — normalización de texto (sin acentos, minúsculas) + match por frase completa o palabras individuales con prefijo. Sin embeddings.

---

### `src/prompts.py`
Dos prompts:
- `BASELINE_SQL_PROMPT`: solo usa schema técnico
- `SEMANTIC_SQL_PROMPT`: usa schema + contexto semántico. Obliga al LLM a combinar todas las reglas SQL con AND y usar los valores exactos del grafo

---

### `src/agent.py`
- `format_schema()`: serializa metadata técnica enriquecida para el prompt (incluye comentarios, hints, sample values, min/max)
- `generate_baseline_sql()` / `generate_semantic_sql()`
- `execute_question()`: función principal llamada desde Streamlit

---

## 7. Comportamiento UI — sección DuckDB (Paso 1)

La carga de CSVs es **completamente automática**: en cuanto el usuario selecciona archivos en el `st.file_uploader`, cada CSV se procesa de inmediato sin necesidad de presionar ningún botón.

- ✅ CSV nuevo → tabla creada, muestra nombre de tabla y cantidad de filas cargadas.
- ⚠️ CSV cuyo nombre ya tiene tabla en DuckDB → aviso amarillo, no se sobreescribe.
- ❌ Error inesperado → mensaje rojo con detalle.
- Se puede subir en **múltiples batches** (la sesión puede volver a abrir el uploader y agregar más CSVs sin perder los anteriores).
- El botón **"Reset DuckDB"** borra `demo.duckdb` sin tocar los CSVs en `data/`.

---

## 8. Comportamiento UI — sección Word (Paso 3)

Luego de ejecutar "Leer Word y generar business graph", se muestra un panel de **métricas del documento** con dos filas de `st.metric`:

| Fila 1 | Fila 2 |
|---|---|
| Títulos (H1) | Términos extraídos |
| Secciones | Conceptos estándar |
| Chunks enviados al LLM | Sinónimos |

El JSON de términos y el Turtle RDF quedan dentro de **expanders colapsados** para no saturar la pantalla.

---

## 9. Ontología RDF (`semantic/ontology.ttl`)

```turtle
@prefix ex: <http://example.com/semantic-layer#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:BusinessConcept       a rdfs:Class .   # clase base (legacy)
ex:StandardBusinessConcept a rdfs:Class . # concepto canónico de negocio
ex:BusinessTerm          a rdfs:Class .   # término / sinónimo
ex:Table                 a rdfs:Class .   # tabla física
ex:Column                a rdfs:Class .   # columna física
ex:TechnicalMapping      a rdfs:Class .   # mapping técnico aprobado

# Propiedades
ex:hasSynonym            rdfs:domain ex:BusinessConcept .
ex:businessDefinition    rdfs:domain ex:BusinessConcept .
ex:sqlRule               rdfs:domain ex:BusinessConcept .
ex:mapsToTable           rdfs:domain ex:BusinessConcept .
ex:mapsToColumn          rdfs:domain ex:BusinessConcept .
ex:belongsToTable        rdfs:domain ex:Column .
ex:synonymOf             .   # BusinessTerm → StandardBusinessConcept
ex:isStandard            .   # literal "true"/"false"
ex:standardLabel         .   # label del estándar asociado
ex:reviewStatus          .   # candidate / approved / rejected
ex:inferenceRationale    .
ex:mappingStatus         .   # candidate / approved / rejected
ex:confidence            .   # high / medium / low
ex:mapsConcept           .   # TechnicalMapping → StandardBusinessConcept
ex:mapsToValue           .
```

---

## 10. Archivos de datos mínimos

### `data/customers.csv`
```
customer_id,customer_name,customer_type,status
1,Juan Perez,RESIDENTIAL,ACTIVE
2,Empresa Norte,COMMERCIAL,ACTIVE
3,Ana Gomez,RESIDENTIAL,ACTIVE
4,Cliente Inactivo,RESIDENTIAL,INACTIVE
```

### `data/invoices.csv`
```
invoice_id,customer_id,amount,status,due_date,payment_plan_flag
101,1,10000,UNPAID,2026-05-10,false
102,1,5000,PAID,2026-05-20,false
103,2,20000,UNPAID,2026-05-05,false
104,3,7000,UNPAID,2026-07-10,false
105,3,3000,UNPAID,2026-04-01,true
106,4,9000,UNPAID,2026-04-15,false
```

**Nota sobre los datos de prueba:** `invoice_id=104` (Ana Gomez, RESIDENTIAL, ACTIVE, UNPAID, due_date futuro) **no** aparece en el resultado esperado de morosidad porque `due_date > CURRENT_DATE`. Solo `invoice_id=101` cumple todas las condiciones → resultado = 10000.

---

## 11. Estado actual de los archivos generados

| Archivo | Estado |
|---|---|
| `data/demo.duckdb` | ✅ existe |
| `semantic/technical_profile.json` | ✅ existe |
| `semantic/technical_graph.ttl` | ✅ existe |
| `semantic/business_graph.ttl` | ✅ existe |
| `semantic/business_terms_review.json` | ✅ existe |
| `semantic/mapping_hypotheses.json` | ✅ existe (3 candidatos, estado `candidate`) |
| `semantic/published_semantic_graph.ttl` | ✅ existe |

---

## 12. Estado actual del `mapping_hypotheses.json`

Los 3 mappings generados están en estado `"candidate"` (no aprobados aún):

| mapping_id | concept_label | tabla | regla SQL | confianza |
|---|---|---|---|---|
| `CustomerActiveStatus` | cliente activo | customers | `status = 'ACTIVE'` | high |
| `CustomerResidentialType` | cliente residencial | customers | `customer_type = 'RESIDENTIAL'` | high |
| `DeudaVencida` | deuda vencida | invoices | `status = 'UNPAID' AND due_date < CURRENT_DATE AND payment_plan_flag = False` | high |

---

## 13. Decisiones de diseño importantes

- **Separación total negocio/técnico:** El LLM extrae términos de negocio en un paso, y mapea a tablas/columnas en otro paso separado. Nunca mezcla responsabilidades en un solo prompt.
- **Humano en el loop:** Ningún mapping llega al grafo publicado sin aprobación explícita del usuario.
- **Sin hardcodes de tablas:** `db.py` carga todos los CSV del directorio `data/` dinámicamente. `mapping_hypothesis_builder.py` obtiene columnas desde el schema real.
- **Carga incremental de CSVs:** `load_csv()` en el adaptador usa `CREATE TABLE` (sin `OR REPLACE`). Si la tabla ya existe la ignora y avisa.
- **Capa DB desacoplada:** toda la lógica de motor de DB vive en `src/adapters/`. Cambiar de DuckDB a Postgres requiere solo crear el adaptador y cambiar `ACTIVE_ADAPTER` en `src/database.py`.
- **Capa de grafos desacoplada:** toda la lógica de triple store vive en `src/adapters/`. Cambiar de Oxigraph a Jena/Stardog requiere solo crear el adaptador y cambiar `ACTIVE_GRAPH_STORE` en `src/graph_store.py`.
- **Ingestión triple a triple con logs:** cada triple propuesto se evalúa individualmente — si ya existe en el store se skipea (preservando la versión aprobada), si es nuevo se ingiere. Cada decisión se loguea con racional. La UI muestra el `IngestReport` en un expander colapsado.
- **Bootstrap automático:** al arrancar la app, si el store Oxigraph está vacío pero los `.ttl` ya existen (sesión previa), `bootstrap_graph_store_if_empty()` los ingiere automáticamente.
- **Matching determinístico:** la resolución sinónimo→concepto usa normalización de texto + match por prefijos. El LLM extrae sinónimos al procesar el Word — esos sinónimos son suficientes para resolver ambigüedad sin embeddings.
- **`metadata_profiler.py` es agnóstico al motor:** recibe `con` como parámetro DBAPI2.
- **Chunking del Word:** secciones de 5000 chars con 500 chars de solapamiento, con header de contexto por chunk.
- **Mermaid vía CDN:** el subgrafo se renderiza con Mermaid desde CDN.

---

## 14. Cómo ejecutar

```bash
source .venv/bin/activate
streamlit run app.py
```

Secuencia de pasos en la UI:
1. Subir CSVs con el file uploader (se cargan automáticamente en DuckDB)
2. Click **"Generar grafo técnico"**
3. Click **"Leer Word y generar business graph"** (subir .docx o usar el default)
4. Revisar conceptos estándar → **"Guardar revisión de estándares"**
5. Click **"Generar hipótesis de mappings"**
6. Revisar mappings → cambiar `mapping_status` a `approved` → **"Guardar mappings editados"**
7. Click **"Publicar grafo semántico aprobado"**
8. Ejecutar pregunta con y sin checkbox semántico

---

## 15. Prerrequisitos

- Python 3.10+ (desarrollado con Python 3.12)
- `.venv` en la raíz del proyecto
- `.env` con `OPENAI_API_KEY=sk-...`
- VS Code abierto sobre la carpeta raíz (no sobre `src/`)
- `src/__init__.py` presente

### `requirements.txt`
```
duckdb
pandas
rdflib
python-docx
streamlit
langchain
langgraph
langchain-openai
python-dotenv
```

---

## 16. Problemas conocidos

| Problema | Detalle |
|---|---|
| Calidad del Word | Si el glosario no menciona explícitamente condiciones, el LLM puede dejar campos vacíos |
| Matching de conceptos | Usa lógica de prefijos/palabras. No usa embeddings, puede fallar con paráfrasis |
| Validación SQL | El SQL generado no se valida antes de ejecutarse en DuckDB |
| RDF en memoria | RDFLib carga todo en RAM. Para escala enterprise usar Jena Fuseki, Neptune o Stardog |
| Mermaid offline | El render de subgrafos requiere CDN |
| mapping_hypotheses.json en `candidate` | Los 3 mappings actuales no están aprobados, el grafo publicado existe pero sin mappings técnicos |

---

## 17. Próximos pasos de evolución

| Paso | Evolución | Objetivo |
|---|---|---|
| 1 | Aprobar mappings en la UI | Completar el flujo hasta tener `published_semantic_graph.ttl` con reglas SQL activas |
| 2 | Validación SQL | Validar columnas, tablas, ausencia de DDL/DML peligroso antes de ejecutar |
| 3 | Mejorar subgrafo Mermaid | Mostrar concepto → sinónimo → regla → tabla → columna |
| 4 | Matching semántico | Reemplazar matching por prefijos con embeddings o búsqueda híbrida |
| 5 | LangGraph formal | Modelar nodos: intent detection, semantic retrieval, SQL generation, validation, execution |
| 6 | MCP tools | Exponer `query_semantic_graph`, `get_dwh_schema`, `run_sql` como herramientas MCP |
| 7 | Migrar RDF store | Pasar de archivos `.ttl` a Jena Fuseki o Neptune |
| 8 | Extracción pipeline | Separar extracción, revisión humana y publicación del grafo en pipelines independientes |
| 9 | Catálogo / data product | Agregar ownership, calidad, data contracts y métricas certificadas |
| 10 | Soporte LLM local | Reemplazar ChatOpenAI por Ollama para demo 100% offline |

---

## 18. Prompt sugerido para iniciar conversación nueva

```
Estoy desarrollando una demo local de capa semántica para Text-to-SQL.
Lee el archivo CONTEXT.md del proyecto para entender la arquitectura,
el flujo gobernado y el estado actual.

El stack es: Streamlit, DuckDB, RDFLib, LangChain y ChatOpenAI.
El flujo tiene 8 pasos con gobierno humano: carga automática de CSVs,
extracción de términos del Word con métricas, revisión de estándares,
propuesta de mappings, aprobación y publicación.

El archivo CONTEXT.md describe todo en detalle. A partir de ahí podemos continuar.
```
