-- PrjWorkfrontLoaderTool database. Identical to the DDL embedded in src/server.py (a test checks it).
-- No table here holds source record values, with one approved exception: option_value_map (the user's stored option mappings).

-- 1. Settings and the API call log
CREATE TABLE app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE api_call_log (
    call_id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    source_system TEXT NOT NULL,
    purpose TEXT NOT NULL,
    http_method TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    http_status INTEGER,
    success INTEGER NOT NULL,
    duration_ms INTEGER,
    records_returned INTEGER,
    error_message TEXT,
    run_id INTEGER
);

CREATE INDEX idx_api_call_log_run ON api_call_log(run_id);

-- 2. Reference data from Workfront (the cache: configuration names and IDs only)
CREATE TABLE cache_refreshes (
    cache_key TEXT PRIMARY KEY,
    refreshed_at TEXT NOT NULL,
    item_count INTEGER NOT NULL,
    changes_json TEXT
);

CREATE TABLE portfolios (
    portfolio_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    refreshed_at TEXT NOT NULL
);

CREATE TABLE parent_objects (
    obj_code TEXT NOT NULL,
    obj_id TEXT NOT NULL,
    name TEXT NOT NULL,
    refreshed_at TEXT NOT NULL,
    PRIMARY KEY (obj_code, obj_id)
);

CREATE TABLE custom_forms (
    category_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    obj_code TEXT,
    fields_extracted_at TEXT NOT NULL,
    last_error TEXT
);

CREATE TABLE form_fields (
    category_id TEXT NOT NULL REFERENCES custom_forms(category_id) ON DELETE CASCADE,
    parameter_id TEXT NOT NULL,
    name TEXT NOT NULL,
    label TEXT,
    data_type TEXT,
    display_type TEXT,
    required INTEGER NOT NULL DEFAULT 0,
    custom_expression TEXT,
    form_order INTEGER,
    PRIMARY KEY (category_id, parameter_id)
);

CREATE INDEX idx_form_fields_parameter ON form_fields(parameter_id);

CREATE TABLE form_field_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id TEXT NOT NULL,
    parameter_id TEXT NOT NULL,
    change_type TEXT NOT NULL,
    old_name TEXT,
    new_name TEXT,
    old_label TEXT,
    new_label TEXT,
    old_value TEXT,
    new_value TEXT,
    extracted_at TEXT NOT NULL
);

CREATE TABLE parameter_option_pulls (
    parameter_id TEXT PRIMARY KEY,
    extracted_at TEXT NOT NULL,
    option_count INTEGER NOT NULL
);

CREATE TABLE parameter_options (
    parameter_id TEXT NOT NULL,
    option_id TEXT NOT NULL,
    name TEXT NOT NULL,
    label TEXT,
    value TEXT,
    is_default INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER,
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (parameter_id, option_id)
);

CREATE TABLE native_fields (
    obj_code TEXT NOT NULL,
    field_name TEXT NOT NULL,
    label TEXT NOT NULL,
    data_type TEXT NOT NULL,
    display_type TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 0,
    max_length INTEGER,
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (obj_code, field_name)
);

-- 3. Source metadata (never record values)
CREATE TABLE source_tables (
    source_id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    modified_at TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    baseline_at TEXT NOT NULL,
    schema_origin TEXT NOT NULL,
    schema_file_path TEXT,
    schema_sha256 TEXT,
    table_id TEXT,
    table_name TEXT,
    record_count INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE source_fields (
    source_id INTEGER NOT NULL REFERENCES source_tables(source_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    position INTEGER NOT NULL,
    discard INTEGER NOT NULL DEFAULT 0,
    loadable INTEGER NOT NULL DEFAULT 1,
    nullable INTEGER,
    type_rule TEXT,
    field_class TEXT NOT NULL,
    source_type_raw TEXT,
    source_expression TEXT,
    referenced_uids_json TEXT,
    lookup_link_field TEXT,
    lookup_table TEXT,
    lookup_field TEXT,
    rollup_function TEXT,
    unsupported_reason TEXT,
    PRIMARY KEY (source_id, source_uid)
);

-- 4. Load definitions and mapping
CREATE TABLE definitions (
    definition_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    obj_code TEXT NOT NULL,
    source_id INTEGER REFERENCES source_tables(source_id),
    key_uid TEXT,
    parent_mode TEXT,
    parent_obj_type TEXT,
    parent_obj_id TEXT,
    relationship_file_path TEXT,
    relationship_sha256 TEXT,
    bypass_required_custom INTEGER NOT NULL DEFAULT 1,
    hash_source_key INTEGER NOT NULL DEFAULT 0,
    mapping_version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE definition_forms (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    category_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (definition_id, category_id)
);

CREATE UNIQUE INDEX idx_definition_one_primary ON definition_forms(definition_id) WHERE is_primary = 1;

CREATE TABLE filters (
    filter_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    operator TEXT NOT NULL,
    value TEXT,
    position INTEGER NOT NULL
);

CREATE TABLE field_map (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    target_kind TEXT,
    target_ref TEXT,
    target_form_category_id TEXT,
    target_display_type TEXT,
    discard INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (definition_id, source_uid)
);

CREATE UNIQUE INDEX idx_field_map_one_source ON field_map(definition_id, target_ref) WHERE target_ref IS NOT NULL;

CREATE TABLE derived_fields (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    name TEXT NOT NULL,
    expression_json TEXT NOT NULL,
    PRIMARY KEY (definition_id, source_uid)
);

CREATE TABLE field_conversions (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    converter TEXT,
    settings_json TEXT,
    option_case_sensitive INTEGER NOT NULL DEFAULT 0,
    bool_true_option_id TEXT,
    bool_false_option_id TEXT,
    PRIMARY KEY (definition_id, target_ref)
);

CREATE TABLE field_map_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    taken_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    mapping_json TEXT NOT NULL
);

CREATE TABLE calc_dispositions (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    disposition TEXT NOT NULL,
    note TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (definition_id, source_uid)
);

-- 5. The one approved exception: the user's stored option mappings (source values, call-outs only)
CREATE TABLE option_value_map (
    option_map_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    source_value_key TEXT NOT NULL,
    source_value_display TEXT NOT NULL,
    option_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (definition_id, target_ref, source_value_key)
);

-- 6. Validation results: summaries and counts only
CREATE TABLE validation_runs (
    validation_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    run_at TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    mapping_version INTEGER NOT NULL,
    settings_fingerprint TEXT NOT NULL,
    rows_total INTEGER NOT NULL,
    rows_selected INTEGER NOT NULL,
    rows_with_problem INTEGER NOT NULL,
    rows_with_warning_only INTEGER NOT NULL,
    rows_clean INTEGER NOT NULL,
    rows_bypassed INTEGER NOT NULL,
    fields_green INTEGER NOT NULL,
    fields_yellow INTEGER NOT NULL,
    fields_red INTEGER NOT NULL,
    calc_fields_undecided INTEGER NOT NULL,
    unsupported_fields INTEGER NOT NULL,
    acknowledged_warnings INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE validation_field_results (
    validation_run_id INTEGER NOT NULL REFERENCES validation_runs(validation_run_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    source_uid TEXT,
    rows_total INTEGER NOT NULL,
    rows_ok INTEGER NOT NULL,
    rows_converted INTEGER NOT NULL,
    rows_trim_changed INTEGER NOT NULL,
    rows_case_changed INTEGER NOT NULL,
    rows_user_mapped INTEGER NOT NULL,
    rows_unresolved INTEGER NOT NULL,
    distinct_unresolved INTEGER NOT NULL,
    rows_blank INTEGER NOT NULL,
    rows_blank_bypassed INTEGER NOT NULL,
    rows_warning INTEGER NOT NULL,
    rows_problem INTEGER NOT NULL,
    status TEXT NOT NULL,
    converter TEXT,
    options_extracted_at TEXT,
    calc_class TEXT,
    PRIMARY KEY (validation_run_id, target_ref)
);

CREATE TABLE validation_issue_counts (
    validation_run_id INTEGER NOT NULL REFERENCES validation_runs(validation_run_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    issue_code TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    PRIMARY KEY (validation_run_id, target_ref, issue_code)
);

-- 7. Runs and relationships
CREATE TABLE load_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL,
    environment TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    requested TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    validation_run_id INTEGER,
    stop_on_failed_record INTEGER NOT NULL,
    stop_on_failed_field INTEGER NOT NULL,
    rows_selected INTEGER NOT NULL DEFAULT 0,
    rows_created INTEGER NOT NULL DEFAULT 0,
    rows_amber INTEGER NOT NULL DEFAULT 0,
    rows_failed INTEGER NOT NULL DEFAULT 0,
    rows_blocked INTEGER NOT NULL DEFAULT 0,
    rows_skipped INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    stop_reason TEXT
);

CREATE TABLE load_run_rows (
    run_id INTEGER NOT NULL REFERENCES load_runs(run_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    source_key TEXT NOT NULL,
    status TEXT NOT NULL,
    obj_id TEXT,
    error_text TEXT,
    failed_fields TEXT,
    PRIMARY KEY (run_id, position)
);

CREATE TABLE crosswalk (
    crosswalk_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_table TEXT NOT NULL,
    source_key TEXT NOT NULL,
    obj_code TEXT NOT NULL,
    obj_id TEXT,
    status TEXT NOT NULL,
    origin TEXT NOT NULL,
    environment TEXT NOT NULL,
    definition_id INTEGER,
    run_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_text TEXT,
    failed_fields TEXT,
    note TEXT,
    UNIQUE (environment, source_table, source_key, obj_code)
);

CREATE INDEX idx_crosswalk_obj ON crosswalk(obj_id);

CREATE TABLE crosswalk_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    file_name TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    environment TEXT NOT NULL,
    mode TEXT NOT NULL,
    rows_added INTEGER NOT NULL,
    rows_changed INTEGER NOT NULL,
    rows_skipped INTEGER NOT NULL,
    rows_rejected INTEGER NOT NULL,
    changes_json TEXT NOT NULL,
    undone_at TEXT
);

CREATE TABLE crosswalk_purged (
    purged_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    purge_id TEXT NOT NULL,
    purged_at TEXT NOT NULL,
    file_name TEXT NOT NULL,
    crosswalk_id INTEGER NOT NULL,
    source_table TEXT NOT NULL,
    source_key TEXT NOT NULL,
    obj_code TEXT NOT NULL,
    obj_id TEXT,
    status TEXT NOT NULL,
    origin TEXT NOT NULL,
    environment TEXT NOT NULL,
    definition_id INTEGER,
    run_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_text TEXT,
    failed_fields TEXT,
    note TEXT,
    restored_at TEXT
);
