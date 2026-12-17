# Logging conventions

The vocabulary every log line in this repo draws from: the `message` names, the
`reason` values, and the field names. Java, the Python scripts and the Prefect
flows all use it, so a query written against one surface works on the others.

How to read the logs of a run is in [logging-operations.md](logging-operations.md).
The schema itself (core fields, correlation, CloudWatch wiring) is in
`nlm-ckn-rnd/docs/proposals/logging-approach.md`. The sites that this
vocabulary replaces are listed in [logging-audit/](logging-audit/README.md).
Where the audit reports proposed a spaced phrase (`"arangodb ready"`), the
name here is the `snake_case` form (`arangodb_ready`).

## 1. Rules for `message`

1. **`snake_case`, fixed, low-cardinality.** Lowercase letters, digits and
   underscores only. No ids, counts, paths, versions or punctuation in the
   string; those are fields. `stats count() by message` must be meaningful.
2. **One name per kind of event, on every surface.** A Java class and a Python
   script that both write tuples emit `tuples_written`. Do not add a
   surface-specific variant.
3. **`<subject>_<event>`**, with the event as a past participle or a fixed
   suffix:

   | Suffix | Meaning |
   | --- | --- |
   | `_started` | A unit of work began. Always paired with a `_finished` or `_failed`. |
   | `_finished` | The unit completed. Carries `duration_ms` and counts. |
   | `_failed` | The unit did not complete. Carries `error_type` and `error` when an exception caused it; otherwise a `reason` (section 5) and the measurement, `rc` or `status_code`. |
   | `_skipped` | The unit was deliberately not run. Carries `reason`. |
   | `_loaded`, `_written`, `_created`, ... | A completed action with a result. |

4. **Name the outcome, not the step.** Log `vertices_inserted` once with counts,
   not `inserting_vertices` followed by `vertices_inserted`.
5. **Per-item events become one count.** Thousands of "could not map gene X"
   lines become one summary line with `records_rejected` and a `reason`
   (section 5). Log the first few items at DEBUG with an id field.
6. **Log with structlog, not `get_run_logger()`.** In production the Prefect
   server is ephemeral (its SQLite database lives on tmpfs and goes with the
   container), so stdout is the only durable record and the Prefect UI is not
   a sink worth bridging. No code uses `get_run_logger()` now.
7. **A new name goes in the tables below in the same PR that first emits it.**
   Reuse an existing name when the meaning matches.

## 2. Registries

### `service`

| Value | Deployable |
| --- | --- |
| `etl-pipeline` | Prefect pipeline flow and the Java and Python worker processes it launches |
| `etl-fetcher` | Prefect fetch flow and its Python workers |
| `ui-backend` | The Django backend (not covered by this repo's audit) |

Add a value here before using it, so `ckn-ui` never appears beside `nlm-ckn-ui`.

### `phase`

Bound once per scope. One of `fetch`, `ontology`, `results`, `archive`. The
release flow's own orchestration lines carry `step` (1, 2 or 3) and no
`phase`; lines from the flows it calls carry their own phase.

### `source`

The fetcher name: `cellxgene`, `opentargets`, `gene`, `uniprot`, `hubmap`.
Transform and tuple-writer lines reuse the same value, plus `nsforest` and
`mapping` for the writers that have no fetcher.

### `outcome`

For `_finished` lines that summarize a source or run: `ok`, `partial`,
`failed`, `skipped`, `cached`. These match `last_outcome` in
`fetch-status.json`.

## 3. Fields

Tier 3 payload fields. Use these names and units; do not invent synonyms.

| Field | Type | Meaning |
| --- | --- | --- |
| `records_in` | int | Arrived at this boundary |
| `records_out` | int | Passed this boundary |
| `records_rejected` | int | Dropped here. Pair with `reason`. |
| `duration_ms` | int | Wall time of the unit, in milliseconds. Never "seconds" text or `_s`. |
| `source_version` | string | The resolved upstream version (Open Targets `26.03`, UniProt `2026_01`) |
| `reason` | string | A value from section 5 |
| `error_type` | string | Exception class name |
| `error` | string | `str(exception)`; the traceback goes in the `exception` field |
| `rc` | int | Subprocess return code |
| `bytes` | int | Size transferred or written |
| `path`, `input_path`, `output_path` | string | File paths |
| `database`, `graph`, `collection` | string | ArangoDB names |
| `attempt`, `max_retries`, `wait_s` | int, int, float | Retry state |
| `artifact` | string | `tuples`, `baseline_dump`, `results_dump`, `golden`, `obo`, `external`, `external_staging` |
| `release_tag`, `run_name` | string | Release identity |

Counts are JSON numbers, never strings. Lists are fields, never message text.
Never log secrets: log whether a variable is set, not its value.

## 4. Levels

| Level | Use |
| --- | --- |
| `ERROR` | The unit failed, or data was lost. Every raise on a failure path is preceded by one `*_failed` ERROR that meets the `_failed` contract in section 1. |
| `WARN` | Degraded but continuing: a fallback was used, a source returned partial data, a retry happened, or a destructive step ran. |
| `INFO` | One line per completed unit of work. The default view of a run. |
| `DEBUG` | Per-item detail and progress. Off in production. |

A `*_started` line is INFO only at phase, flow and subprocess boundaries;
elsewhere drop it and log the `_finished` line.

## 4a. Logging from Java

Java logs through SLF4J, with Logback and `logstash-logback-encoder` writing
one JSON object per line to stdout (`src/main/resources/logback.xml`). The
Prefect flow forwards a JSON line from the JVM as it is, so its level and
fields survive.

- **Call `Events`, not `System.out`.** `Events.info(LOG, "vertices_inserted",
  "collection", name, "records_out", n)` logs a fixed `snake_case` message and
  fields given as alternating keys and values. A number stays a number in the
  JSON. A field whose value is null is left out. `Events.failure(LOG, message, cause, ...)` adds `error_type`, `error`
  and the stack trace in `exception`. `LOG` is
  `LoggerFactory.getLogger(TheClass.class)`, which becomes the `logger` field.
- **Wrap each `main()` in `RunLog.run`.** `RunLog.run("TheClass", body,
  "args", ...)` binds the context, logs `run_started` with the fields given,
  then `run_finished` (`outcome=ok`, `duration_ms`), or `run_failed` with the
  exception before rethrowing it. The exit status does not change.
- **Context comes from the environment.** `CORRELATION_ID`, `GIT_SHA` and
  `PHASE` become `correlation_id`, `release` and `phase` on every line.
  `service` is `etl-pipeline`. A missing `CORRELATION_ID` is a fresh UUID and
  a missing `GIT_SHA` is `unknown`, as in Python.
- **Scoped fields use the MDC.** `OntologyGraphBuilder` builds two graphs in one process, so it binds `graph` while it loads each one and every event in between carries it.
- **`LOG_FORMAT=console`** writes readable lines for local runs. Any other
  value, or none, writes JSON.
- **stdout is for log lines only.** Logback's own status messages are turned
  off, because anything else on stdout reaches the log as a
  `subprocess_output` line.
- A library class does not configure logging. It logs through `Events` and
  leaves the setup to `logback.xml`.

## 5. `reason` values

For `records_rejected` and `*_skipped` and `*_failed` lines. Lowercase
`snake_case`. Add to this table, do not free-text.

| Reason | Where it applies |
| --- | --- |
| `no_data` | A fetched entry was empty, so it produces no tuples (gene, protein) |
| `deprecated_term` | An ontology term (MONDO, CL, UBERON, SO) is deprecated |
| `unmapped_ensembl` | An Ensembl id has no gene name |
| `unmapped_entrez` | A gene name has no Entrez id |
| `unmapped_name` | An Entrez id has no gene name |
| `missing_rsid` | A variant has no RS id |
| `missing_drug_id` | A pharmacogenetics row has no drug id |
| `missing_dataset_or_collection` | A dataset version has no dataset or collection |
| `no_cl_id` | A cluster has no Cell Ontology id |
| `bad_cl_curie` | A Cell Ontology CURIE has an unexpected form |
| `invalid_vertex` | A tuple subject or object is not a valid vertex |
| `no_label` | A triple's predicate has no label |
| `taxon_constraint` | A triple is an RO taxon-constraint relation (ontology metadata, not biology) |
| `label_filtered` | An edge label was not reviewed for that pair of collections (see `edges_dropped_by_label_filter`) |
| `missing_endpoint` | An edge's subject or object vertex was not inserted (for example a deprecated term) |
| `invalid_edge_label` | An edge predicate label is null or filtered |
| `not_a_triple` | A tuple has neither 3 nor 5 elements |
| `blank_node` | A triple contains a blank node |
| `parse_failed` | A value could not be parsed (string list, gene record) |
| `unrecognized_collection` | An edge has no known ArangoDB collection |
| `dangling_edge` | An edge references a vertex that was not loaded |
| `dump_exists` | A phase was skipped because its dump is already present |
| `up_to_date` | Output is newer than input |
| `fresh` | A fetch was skipped because the last success is recent |
| `no_marker` | No fetch-info marker exists, so resume |
| `code_changed` | The fetch code hash differs from the marker |
| `expired` | The marker is older than the allowed age |
| `invalid_marker` | The marker is missing or malformed |
| `empty` | A cache file is empty |
| `missing_sentinel` | A cache file lacks its sentinel key |
| `not_found` | An expected input or artifact is absent |
| `rate_limited` | The upstream returned HTTP 429 |
| `not_in_summary` | A cached CELLxGENE dataset is named by no master dataset summary |
| `no_publication` | A CELLxGENE dataset has no publication DOI, so it is kept without a Publication vertex or source edge |
| `no_ensembl_id` | A gene name has no Ensembl id |
| `invalid_ontology_id` | A term has the placeholder ontology id `GOREL` |
| `no_id_or_number` | A term matched no ontology id and number |
| `missing_context` | A fetcher's input (gene data, dataset ids, an earlier source's results) was not built |
| `archive_failed` | An older HuBMAP table could not be moved to `.archive/`, so it was deleted |
| `http_error` | The upstream returned a non-success status; add `status_code` |
| `nonzero_exit` | A subprocess exited with a non-zero `rc` |
| `missing_directory` | A directory an upload expects (`data/obo/`, the external cache) does not exist |
| `no_owl_files` | `OntologyDownloader` exited 0 but left no `.owl` files in `data/obo/` |

## 6. Message vocabulary

Names below are the contract. The fields listed are the ones a line carries
in addition to the core fields and the common ones in section 3. The audit
reports give the source line each name replaces.

`python/tests/LoggingVocabularyTestCase.py` enforces the contract: it reads the
event names out of the Python and Java sources and fails on one that has no row
in the first column of a table here. A row may name several events. An event
name that is not a literal cannot be read, so use a literal.

No code writes to the console directly. Ruff's `T20` rule rejects `print` in
`python/src` (the `__main__` demos and the validator's own output are exempt),
and `NoConsoleOutputTest` rejects `System.out` and `System.err` in Java main.

### Run and phase lifecycle (every surface)

| Message | Level | Fields |
| --- | --- | --- |
| `run_started` | INFO | `main_class` or `script`, effective config (`run_name`, dirs), `args` |
| `run_finished` | INFO | `outcome`, `duration_ms`, summary counts. Pipeline: `phases_run`, `phases_skipped`, `phase_durations_ms` (an object keyed by phase), `phases` (an object keyed by phase holding what that phase's `phase_finished` reported) |
| `run_failed` | ERROR | `error_type`, `error`, `duration_ms`; `phase` (the one in progress, or none) and, in the pipeline flow, `task` (the innermost function in `pipeline.py` on the stack) |
| `config_resolved` | INFO | Once per flow: `run_name`, `release_tag`, `s3_enabled`, phase flags, `refresh_sources` (fetch), `java_opts`, `jar_key`, `git_commit`, `fetch_code_hash`. The pipeline flow also logs `arango_local`, `flow_run_id` and, on Batch, `batch_job_id` |
| `phase_started` | INFO | `phase` |
| `phase_finished` | INFO | `phase`, `duration_ms`, counts. Pipeline: `jar_key`, `run_name`, `dump` and `dump_bytes`; `tuple_files` and `tuple_bytes` for `results`. Pipeline totals of what the phase's child processes logged: `loads` (an object keyed by event: `vertices_inserted`, `edges_inserted`, `tuples_file_processed`, `graph_loaded`, `induced_graph_created`, `tuples_written`; each holds `events` and the sums of `records_in`, `records_out`, `records_rejected`, `deduped_removed`, `edges`, `triples`, `quintuples`, `vertices_written` and `edges_written`; no other field is summed) and `database_totals` (an object keyed by database: the `vertex_total` and `edge_total` from the last `database_summary` that carried either; each is optional, and a summary with neither leaves the earlier entry as it was). Each is left out when the phase's children logged nothing for it. The totals come from the structured lines the flow forwards, so `LOG_FORMAT=console`, where children write to the terminal directly, reports none |
| `phase_skipped` | INFO | `phase`, `reason` (`dump_exists`), `force`, and `jar_key` or `run_name` where they identify the dump |
| `subprocess_started` | INFO | `phase`, `argv`, `cwd`; no secrets in `argv` |
| `subprocess_finished` | INFO | `phase`, `rc`, `duration_ms` |
| `subprocess_failed` | ERROR | `phase`, `reason=nonzero_exit`, `rc`, `duration_ms`; `oom_suspected=true` when `rc` is 137 or -9 |
| `subprocess_pipes_held` | WARN | `phase`, `grace_s`; the child exited but a descendant still holds its output pipes, so the flow stopped waiting for them |
| `subprocess_output` | INFO (stdout), WARN (stderr) | `stream`, `line`, `truncated`; a child line that is not already a structured record. Structured child lines pass through unchanged. |
| `source_versions_resolved` | INFO | `source`, `source_version` per source |

### Fetch (`DataFetcher`, `fetch.py`, `_common.py`)

| Message | Level | Fields |
| --- | --- | --- |
| `fetch_plan` | INFO | `source`, `ids_total`, `ids_cached`, `ids_pending` |
| `fetch_finished` | INFO | `source`, `source_version`, `outcome`, `records_in`, `records_out`, `records_rejected`, `duration_ms`, `path`; the ID-based fetchers add `n_retryable` and `n_exhausted` (failed IDs still under, and at, the attempt cap), HuBMAP adds `n_present`, `n_archived` and `n_downloaded`; one per `run()`, so the Open Targets rejects are counted across batches |
| `fetch_batch_done` | DEBUG | `source`, `n_ok`, `n_failed` |
| `fetch_checkpoint_saved` | DEBUG | `source`, `path`, `records_out` (the batch appended) |
| `fetch_skipped_fresh` | INFO | `source`, `age_hours`, `max_age_hours` |
| `fetch_using_cache` | WARN | `source`, `reason`, `records_loaded` |
| `fetch_rate_limited` | WARN | `source`, `attempt`, `max_retries`, `wait_s` |
| `fetch_item_failed` | WARN | `source`, `id`, `error_type`, `error` |
| `fetch_item_unexpected_error` | ERROR | `source`, `id`, `error_type`, `error` |
| `fetch_failed` | ERROR | `source`, `error_type`, `error` |
| `fetch_context_missing` | ERROR | `source`, `error` |
| `fetch_checkpoint_resumed` | INFO | `source`, `path`, `records_loaded` |
| `fetch_cache_loaded` | INFO | `source`, `path`, `records_loaded` |
| `fetch_status_unreadable` | WARN | `path`, `error_type`, `error` |
| `fetch_cache_decision` | INFO (WARN for `reason=invalid_marker`) | `decision` (`force` or `resume`), `reason`, `source` (`s3` or `local`), `threshold_hours`, and when known `age_hours`, `cached_hash`, `current_hash` |
| `fetch_info_written` | INFO | `validated`, `files_ok`, `files_missing`, `commit` |
| `fetch_info_unreadable` | WARN | `source` (`s3` or `local`), `error_type`, `error` |
| `cache_file_unreadable` | WARN | `file`, `error_type`, `error` |
| `cache_file_removed` | WARN | `file`, `reason`, and `key` for `missing_sentinel` |
| `cache_entries_cleared` | INFO | `records_out`, `files_touched` |
| `fetch_source_status` | INFO (WARN unless `outcome` is `ok`, `skipped` or `cached`) | `source`, `outcome` (the source's `last_outcome` in `fetch-status.json`, or `unknown`), `last_success_at`, `age_hours`; one per source at the end of the fetch flow, so a stale or failing source can alert |
| `git_commit_unavailable` | WARN | `error_type`, `error`; the commit is then recorded as `unknown` |
| `external_source_empty` | ERROR | `file`, `source` |
| `external_files_validated` | INFO | `files_ok`, `bytes` |
| `external_files_invalid` | ERROR | `files`: a list of `{file, reason}`; logged before `validate_external_files` raises |
| `external_cache_cleaned` | INFO | `records_out` (files removed, 0 when none) |
| `hubmap_download_failed` | ERROR | `organ`, `version`, `reason=http_error`, `status_code`, `url` |
| `hubmap_table_removed` | WARN | `path`, `reason=archive_failed` |
| `hubmap_urls_unresolved` | WARN | `n_failed`, `failures` |
| `hubmap_no_urls_configured` | WARN | |
| `results_dir_unreadable` | ERROR | `results_dir`, `error_type`, `error` |
| `no_nsforest_results` | ERROR | `results_dir` |
| `dataset_ids_failed` | ERROR | `error_type`, `error` |
| `gene_context_failed` | ERROR | `error_type`, `error` |
| `pubmed_fetch_failed` | WARN | `pmid`, `reason=http_error`, `status_code` |
| `gene_search_empty` | WARN | `name` |
| `gene_search_failed` | WARN | `name`, `reason=http_error`, `status_code` |
| `gene_fetch_failed` | WARN | `gene_id`, `reason=http_error`, `status_code` |
| `uniprot_http_error` | ERROR | `url`, `status_code`, `body` (first 500 characters of the response text); the error is then re-raised |
| `idmapping_job_pending` | DEBUG | `job_id`, `job_status`, `wait_s`; one per poll of a UniProt id mapping job |
| `idmapping_batch_fetched` | DEBUG | `n_fetched`, `total`; paging progress |

### Transform and tuple writers

| Message | Level | Fields |
| --- | --- | --- |
| `transform_finished` | INFO | `source`, `input_path`, `output_path`, `records_in`, `records_out`, `records_rejected`, `duration_ms`; the records are the dict-valued entries, not the id lists a fetcher stores beside them, and `records_out` counts the non-empty ones |
| `transform_skipped_up_to_date` | INFO | `source`, `input_mtime`, `output_mtime` |
| `gene_parse_failed` | WARN | `gene_id`, `error_type`, `error` |
| `no_h5ad_asset` | WARN | `dataset_version_id`, `filetypes`; the dataset's CELLxGENE link is left unset |
| `tuple_writer_started` | INFO | `source`, `input_path`, `records_in` |
| `tuple_writer_dataset` | INFO | `source` (`nsforest`, `mapping`), `file`, `records_in`, `tuples_out`, and `records_rejected` where the writer counts them (mapping); one per results file |
| `tuple_writers_finished` | INFO | `duration_ms`, `tuples_out` (an object keyed by `source`: the tuples each writer wrote) |
| `input_missing` | ERROR | `input` (the file's name without `.json`, e.g. `gene_transformed`), `path` (the writer then raises) |
| `tuples_written` | INFO | `output_path`, `records_out`, `records_rejected`, `deduped_removed`, `duration_ms` |
| `records_rejected` | WARN | `source`, `reason`, `records_rejected`, `sample` (a short list of ids); one per reason |
| `records_flagged` | WARN | `source`, `reason`, `records_flagged`, `sample`; records kept despite a problem (a deprecated term the tuple still uses) |
| `string_list_parse_failed` | WARN | `value` (first 80 characters), `error_type`, `error`; one per malformed cell, which `ProductionDataValidator` flags before the ETL runs |
| `gene_mapping_loaded` | INFO | `source` (`local`, `s3`, `biomart`), `path` or `uri`, `age_hours` (local and S3), `records_out`, `duration_ms` (BioMart), and `reason` (`expired` or `not_found`) when an earlier source was passed over |
| `gene_mapping_cached` | INFO | `uri` |
| `gene_mapping_cache_failed` | WARN | `uri`, `error_type`, `error` |
| `gene_mapping_s3_error` | WARN | `uri`, `error_type`, `error`; the mapping is then taken from BioMart. A missing object is not an error: it is `reason=not_found` on `gene_mapping_loaded` |
| `biomart_retry` | WARN | `attempt`, `max_retries`, `wait_s`, `error_type`, `error` |
| `gene_ids_collected` | INFO | `kind` (`ensembl`, `entrez`), `records_in` (unique gene names), `records_out` (unique ids), `records_rejected` (names with no id) |
| `gene_id_unmapped` | DEBUG | `reason` (`no_ensembl_id`, `unmapped_ensembl`, `unmapped_entrez`, `unmapped_name`), `id`; one per lookup miss, so off in production |
| `ontology_term_skipped` | DEBUG | `reason` (`invalid_ontology_id`, `no_id_or_number`), `term` |
| `tissue_terms_unknown` | WARN | `organ`, `n_terms_unknown`, `terms`; one per resolved summary |
| `mapping_dataset_version_id_missing` | WARN | `file`, `error`; the mapping file adds no reference dataset |
| `gene_names_collected` | INFO | `n_files`, `records_out` |
| `uberon_root_missing` | WARN | `path` (a harvester file with no root row) or `organ` (once per organ per process) |
| `summary_organ_missing` | WARN | |
| `summary_missing` | WARN | `results_file` |
| `results_missing_vs_manifest` | WARN | `file`, `results_dir` |
| `manifest_check_failed` | WARN | `error_type`, `error` |
| `results_uuid_added` | INFO | `file`, `rows` |

### Ontology and graph load (Java and Python)

| Message | Level | Fields |
| --- | --- | --- |
| `ontology_downloaded` | INFO | `ontology`, `version_new`, `url`, `status_code`, `bytes`, `duration_ms` |
| `ontology_updated` | INFO | `ontology`, `version_prev` (left out when unreadable), `version_new`, `archived_to`, and the download fields of `ontology_downloaded` |
| `ontology_unchanged` | INFO | `ontology`, `version_cur`, `version_new`, and the download fields of `ontology_downloaded` |
| `ontology_version_not_found` | WARN | `file`; the download is then kept as the newer one |
| `ontology_file_parsing` | DEBUG | `file` |
| `ontology_download_failed` | ERROR | `ontology`, `url`, `error_type`, `error`, `duration_ms`; the current file is kept and the other URLs are still tried |
| `ontologies_downloaded` | INFO | `records_in` (URLs), `records_out`, `records_rejected` (failed URLs), `duration_ms`; the run then fails if any URL failed |
| `ontology_slimmed` | INFO | `input_file`, `output_file`, `mode`, `records_out`, `records_rejected`, `duration_ms` |
| `ontology_slim_empty` | WARN | `input_file`, `output_file`, `mode`; the slim kept no classes |
| `ontology_file_archived` | INFO | `from`, `to` |
| `taxon_lineages_built` | INFO | `taxa_count`, `permitted_taxa_count` |
| `ontology_files_not_found` | ERROR | `pattern`, `dir`; logged before the run fails |
| `ontology_file_parsed` | INFO | `file`, `purl`, `version_iri` (both left out when the file has none), `records_out` (terms), `records_rejected` and `rejected_by_reason` (left out when nothing was passed over; reasons `no_underscore_in_term`, `non_ontology_id`, `duplicate_label`), `duration_ms`; ties a run to the ontology versions it loaded |
| `ontology_elements_parsed` | INFO | `records_in` (files), `records_out` (terms), `duration_ms` |
| `triples_collected` | INFO | `file`, `records_in`, `records_out`, `records_rejected`, `duration_ms` |
| `triple_namespaces_selected` | DEBUG | `file`, `namespaces` |
| `ontology_imports_reported` | INFO | `file`, `root_ns`, `imports`, `class_namespaces`; from `--report-imports` |
| `ontology_imports_report_failed` | ERROR | `file`, `error_type`, `error`; the report goes on to the next file |
| `unique_triples_collected` | INFO | `files`, `records_in`, `records_out`, `duration_ms` |
| `triples_skipped` | WARN | `records_rejected`, `reason` |
| `vertices_constructed` | INFO | `records_in` (triples), `records_out` (new vertices), `records_rejected` (named nodes that are not a valid vertex), `duration_ms` |
| `triples_filtered` | INFO | `stage` (`vertices` or `edges`), `reason`, `records_rejected`; triples that made no vertex or edge by design, one per reason. A triple with a literal object is an attribute and is not counted |
| `vertices_updated` | INFO | `records_in`, `records_out`, `duration_ms` |
| `vertices_inserted` | INFO | `records_in`, `records_out` (inserted), `updated`, `skipped` (deprecated), `records_rejected` (failed), `deprecated_terms_file` (when any were skipped), `duration_ms`; the run then fails if any failed |
| `edges_constructed` | INFO | `records_in`, `records_out`, `records_rejected`, `duration_ms` |
| `edges_updated` | INFO | `records_in`, `records_out`, `duration_ms` |
| `edges_inserted` | INFO | `records_in`, `records_out` (inserted), `updated`, `skipped` (an endpoint vertex is missing), `records_rejected` (failed), `duration_ms`; the run then fails if any failed |
| `edge_labels_written` | INFO | `path`, `records_out` |
| `edges_dropped_by_label_filter` | WARN | `edge_collection`, `records_rejected`, `label_counts` |
| `insert_failed` | ERROR | `operation` (`insert` or `update`), `collection`, `key`, `error_type`, `error`; the first 5 per call only, then the summary counts the rest |
| `edge_skipped` | WARN | `records_rejected`, `reason` (`unrecognized_collection` or `missing_endpoint`) |
| `tuples_file_processed` | INFO | `tuples_file`, `records_in`, `triples`, `quintuples`, `records_rejected`, `rejected_by_reason` (an object, left out when nothing was rejected), `duration_ms`; one line per file, the per-step `vertices_*` and `edges_*` lines of `ResultsGraphBuilder` are DEBUG |
| `tuples_file_failed` | ERROR | `tuples_file`, `error_type`, `error`, `duration_ms`; logged before the run fails |
| `tuples_files_listed` | INFO | `dir`, `files` |
| `tuples_files_not_found` | ERROR | `pattern`, `dir` |
| `graph_loaded` | INFO | `graph`, `records_out` (vertices), `edges`, `records_rejected` (edges with an endpoint outside the graph), `duration_ms` |
| `source_graph_loaded` | INFO | `vertices`, `edges`, `duration_ms` |
| `hierarchy_enriched` | INFO | `prefix`, `strategy`, `labels` (left out when none), `vertices_added`, `edges_added`, `duration_ms` |
| `hierarchy_skipped` | DEBUG | `prefix`, `strategy` |
| `induced_subgraph_extracted` | INFO | `records_in` (graph vertices), `source_collection`, `source_vertices`, `reachable_vertices`, `records_out` (induced edges), `max_depth`, `duration_ms` |
| `induced_subgraph_empty` | WARN | `reason` (`no_source_vertices`), `source_collection` |
| `induced_graph_created` | INFO | `graph`, `database`, `vertices_written`, `edges_written`, `vertex_collection_count`, `edge_collection_count`, `duration_ms` |

### ArangoDB administration

| Message | Level | Fields |
| --- | --- | --- |
| `arangodb_container_started` | INFO | `port`, `volume_kind` (`named_volume` or `bind_mount`), `duration_ms` |
| `arangodb_container_reused` | INFO | `container_id`, `port` |
| `arangodb_container_removed` | INFO | `container_id`, `status` |
| `arangodb_ready` | INFO | `port`, `duration_ms` |
| `arangodb_client_created` | INFO | `host`, `port`, `ssl`, `user`; Java, never the password |
| `arangodb_config_missing` | ERROR | `variable`; Java, logged before the run fails |
| `arangodb_endpoint_resolved` | INFO | `mode`, `scheme` (remote only), `host`, `port`, `container_id` |
| `arangodb_insecure_scheme` | WARN | `reason=unencrypted_credentials`, `host`; remote mode with `ARANGO_DB_SCHEME=http`, so root credentials cross the network unencrypted |
| `arangodb_data_wiped` | INFO | `kind` (`named_volume` or `bind_mount`), `volume` or `path` |
| `arangodb_volume_removal_failed` | WARN | `volume`, `error_type`, `error` |
| `docker_unreachable` | WARN | `error_type`, `error` |
| `arangodump_finished` | INFO | `dump_label`, `file_count`, `bytes`, `rc`, `duration_ms` |
| `arangorestore_finished` | INFO | `dump_label`, `rc`, `duration_ms` |
| `arangodump_failed`, `arangorestore_failed` | ERROR | `dump_label`, `reason=nonzero_exit`, `rc`, `duration_ms`, `output` (last 32 KiB of the tool's output); logged before the task raises |
| `arangodump_output`, `arangorestore_output` | DEBUG | `dump_label`, `output` (last 32 KiB); the tool's output on success |
| `arangorestore_reported_errors` | WARN | `dump_label`, `error_lines`, `sample` (first three); `arangorestore` exited 0 but printed `ERROR` lines |
| `arangodb_port_lookup_failed` | WARN | `container_id`, `port` (the fallback), `error_type`, `error` |
| `graph_sidecar_export_failed` | ERROR | `database`, `kind` (`graphs` or `analyzers`), `error_type`, `error`; every database is still attempted before the task raises |
| `ontologies_download_failed` | ERROR | `phase`, `reason=no_owl_files`, `path`; logged before the task raises |
| `database_created` | INFO | `database` |
| `database_dropped` | WARN | `database` |
| `graph_created` | INFO | `database`, `graph` |
| `graph_dropped` | WARN | `database`, `graph` |
| `vertex_collection_created`, `edge_definition_created` | DEBUG | `graph`, `collection`; dozens per run |
| `vertex_collection_deleted`, `edge_definition_deleted` | WARN | `graph`, `collection` |
| `vertex_example` | DEBUG | `collection`, `document` (one random document per vertex collection) |
| `graph_recreated` | INFO | `database`, `graph` |
| `graph_already_present` | INFO | `database`, `graph` |
| `graph_recreate_failed` | ERROR | `database`, `graph`, `reason=http_error`, `status_code` |
| `graph_sidecars_exported` | INFO | `database`, `graph_count`, `analyzer_count` |
| `analyzers_and_views_created` | INFO | `database`, `duration_ms` |
| `analyzers_delete_skipped` | DEBUG | `database`, `step` (`delete_view` or `delete_analyzers`), `error_type`, `error`; usually nothing existed to delete |
| `view_link_skipped` | WARN | `collection`, `database` |
| `collection_counted` | INFO | `database`, `collection`, `kind`, `records_out` (read back from `.count()`) |
| `database_summary` | INFO | `database`, `vertex_total`, `edge_total` |

### Artifacts, S3 and release

| Message | Level | Fields |
| --- | --- | --- |
| `jar_resolved` | INFO | `source` (`cache`, `maven`, `s3`), `bytes`, `jar_key`, `duration_ms` |
| `s3_sync_finished` | INFO | `direction` (`up`, `down`), `s3_uri`, `objects_transferred`, `objects_skipped` (unchanged), `bytes` transferred, `duration_ms`, and `artifact` when the caller names one |
| `s3_upload_finished` | INFO | `artifact` when named, `s3_uri`, `bytes` (the archive), `files`, `members_skipped` (`.archive/` members left out), `kms_encrypted` (never the key id), `duration_ms` |
| `s3_download_finished` | INFO | `artifact` when named, `s3_uri`, `bytes` (the archive), `files` extracted, `links_skipped`, `path_traversal_skipped`, `duration_ms` |
| `tar_members_skipped` | WARN | `artifact` when named, `s3_uri`, `links`, `path_traversal`; only when something was skipped |
| `artifact_cache_hit` | INFO | `artifact`, `path`, and `jar_key` and `run_name` where they key the dump |
| `artifact_upload_skipped` | WARN | `artifact`, `reason` |
| `build_version_unavailable` | WARN | `component` (`java` or `python`), `error_type`, `error`; the version line is left out of `build-info.txt` |
| `git_commit_unavailable` | WARN | `error_type`, `error`; the commit is then recorded as `unknown` |
| `external_cache_promoted` | INFO | `objects_copied`, `src_prefix`, `duration_ms`; WARN when 0 |
| `release_dir_validated` | INFO | `records_out` (NSForest files) |
| `tuple_files_validated` | INFO | `records_out` (files), `bytes` |
| `tuple_file_empty` | WARN | `file`, `bytes` (an empty file, an empty JSON list, or an empty `tuples` array) |
| `tuple_file_size_outlier` | WARN | `file`, `bytes`, `family` (the file name up to its first `_`, `-` or `.`), `family_files`, `family_median_bytes`; a non-empty file under a tenth of the median of its family, in a family of at least three files. The file is kept and the run goes on |
| `production_promotion_finished` | INFO | `run_name`, `objects`, `bytes`, `duration_ms` |
| `release_started` | INFO | `release_tag`, `run_name`, `github_repo`, `tar_source`, `release_config` (path or URL), `max_fetch_age_hours`, `fetch_mode`, `refresh_sources`, `java_opts`, `hubmap_url_count`, `s3_enabled`; once per run, and only on Batch, `batch_job_id` and `cloudwatch_log_url` (the log group, not a stream) |
| `release_tarball_fetched` | INFO | `source_kind` (`https`, `s3`, `local`), `uri` or `path`, `bytes`, `duration_ms` |
| `release_tarball_extracted` | INFO | `nsforest_files`, `hubmap_urls` (count written), `manifest_rows`, `files_skipped` (links and path-traversal members), `duration_ms`; a `tar_members_skipped` WARN (`artifact=release_tarball`) precedes it when `files_skipped` is not 0 |
| `release_manifest_merged` | INFO | `records_out` (rows in the unioned `master_s3_manifest.csv`) |
| `results_promoted_to_latest` | INFO (WARN when 0) | `objects_copied` |
| `release_config_saved` | INFO | `path` |
| `release_step_failed` | ERROR | `step` (1, 2, 3, or `config` for validation before step 1), `release_tag`, `run_name`, `error_type`, `error`, `retry_command` (re-runs the whole release with its non-default `--run-name`, `--github-repo`, `--tar-source` and `--release-config`; finished work is reused); logged before the flow re-raises |
| `release_promotion_failed` | ERROR | `release_tag`, `error_type`, `error` |
| `release_finished` | INFO | `release_tag`, `run_name`, `duration_ms`, `force_fetch`, `step_durations_ms` (an object keyed `extract`, `fetch`, `etl`, `promote`) |
| `github_status_posted` | INFO | `state`, `status_code`, `log_url_attached` |
| `github_status_skipped` | WARN | `state`, `missing_vars` (names only, never values) |
| `github_status_failed` | WARN | `state`, then `reason=http_error`, `status_code` and `error` (response body, 500 characters), or `error_type` and `error` for other failures |
| `arango_password_fetch_failed` | ERROR | `secret_id`, `error_type`, `error` |

### Validation

| Message | Level | Fields |
| --- | --- | --- |
| `validation_finding` | ERROR or WARN, by finding severity | `check`, `path`, `detail` |
| `validation_finished` | INFO | `n_errors`, `n_warnings`, `data_dir`, `exit_code`, `duration_ms` |

`ProductionDataValidator --json` is machine output, not a log: it stays on
stdout, and the validator sends its log lines to stderr on every invocation. The
validator is run by hand, so it defaults to `LOG_FORMAT=console` (readable
lines); set `LOG_FORMAT=json` for JSON lines.

## 7. Open points

- The UI (`ui-backend`) vocabulary (`request_finished` and friends) belongs to
  the `nlm-ckn-ui` repo and is not defined here.
- `source_version` for each source is read back from `fetch-status.json` and
  logged as `source_versions_resolved`, by the fetch flow and again by the
  pipeline flow. A source that recorded no version is left out.
