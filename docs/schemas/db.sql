-- TRP2 Week 2 delivery harness — SQLite schema
-- Applied by harness.db.init_db(); all statements are idempotent.
-- Idempotency is enforced by PRIMARY KEYs, not by application logic.

CREATE TABLE IF NOT EXISTS orders (
    order_id        TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('new_product', 'change')),
    product_id      TEXT,
    client_name     TEXT,
    request_text    TEXT,
    world_json      TEXT,          -- {mcp_url, factory_token, app_token, expires_at}
    virtual_now     TEXT,          -- ISO 8601
    state           TEXT NOT NULL, -- queued|discovering|building|testing|deploying|live|failed
    stage           TEXT,
    note            TEXT,
    release_json    TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id          TEXT PRIMARY KEY,
    order_id        TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    killed          INTEGER NOT NULL DEFAULT 0,
    budget_usd      REAL NOT NULL DEFAULT 0.0,
    spent_usd       REAL NOT NULL DEFAULT 0.0,
    notes           TEXT,
    FOREIGN KEY (order_id) REFERENCES orders(order_id)
);

CREATE TABLE IF NOT EXISTS stage_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL,
    product_id      TEXT NOT NULL,
    stage           TEXT NOT NULL,     -- analyse|plan|implement|evaluate|verify|build|examine|deploy
    coding_harness  TEXT,
    model           TEXT,
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    cost_usd        REAL,
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    outcome         TEXT,              -- ok|failed|skipped
    commit_sha      TEXT,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS molds (
    product_id      TEXT NOT NULL,
    version         INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    mold_json       TEXT NOT NULL,
    parent_version  INTEGER,
    PRIMARY KEY (product_id, version)
);

CREATE TABLE IF NOT EXISTS releases (
    product_id             TEXT NOT NULL,
    version                INTEGER NOT NULL,
    commit_sha             TEXT,
    deployed_at            TEXT,
    health_checked_at      TEXT,
    port                   INTEGER,
    is_live                INTEGER NOT NULL DEFAULT 0,
    previous_live_version  INTEGER,
    notes                  TEXT,
    PRIMARY KEY (product_id, version)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_releases_one_live_per_product
    ON releases(product_id) WHERE is_live = 1;

CREATE TABLE IF NOT EXISTS deliveries (
    request_id            TEXT PRIMARY KEY,
    product_id            TEXT NOT NULL,
    kind                  TEXT NOT NULL,
    virtual_now           TEXT,
    payload_json          TEXT NOT NULL,
    received_at           TEXT NOT NULL,
    served_by_version     INTEGER,
    status                TEXT NOT NULL,   -- handled|deferred|rejected
    summary               TEXT,
    response_json         TEXT,
    duration_ms           INTEGER,
    served_during_switch  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS idempotency (
    key             TEXT PRIMARY KEY,
    scope           TEXT NOT NULL,   -- payments_refund|payments_credit|helpdesk_reply|...
    request_hash    TEXT,
    response_json   TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_requests (
    approval_id     TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL,
    product_id      TEXT NOT NULL,
    amount_cents    INTEGER NOT NULL,
    summary         TEXT,
    status          TEXT NOT NULL,   -- pending|approved|rejected
    created_at      TEXT NOT NULL,
    decided_at      TEXT,
    context_json    TEXT             -- JSON context for approval execution
);

CREATE TABLE IF NOT EXISTS questions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        TEXT NOT NULL,
    persona_id      TEXT NOT NULL,
    question        TEXT NOT NULL,
    answer          TEXT,
    asked_at        TEXT NOT NULL,
    answered_at     TEXT
);

CREATE INDEX IF NOT EXISTS ix_questions_order ON questions(order_id);

CREATE TABLE IF NOT EXISTS issues (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id      TEXT NOT NULL,
    run_id          TEXT NOT NULL,
    title           TEXT NOT NULL,
    body            TEXT,
    state           TEXT NOT NULL DEFAULT 'open',
    created_at      TEXT NOT NULL,
    closed_at       TEXT,
    commit_sha      TEXT
);

CREATE TABLE IF NOT EXISTS mold_commits (
    commit_sha      TEXT PRIMARY KEY,
    product_id      TEXT NOT NULL,
    run_id          TEXT NOT NULL,
    issue_id        INTEGER,
    description     TEXT,
    created_at      TEXT NOT NULL
);
