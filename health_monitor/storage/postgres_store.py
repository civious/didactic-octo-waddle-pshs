"""Notes for moving history into PostgreSQL when one database serves many monitors.

SQLite is the implemented backend (see sqlite_store.py). The aggregate SQL there
ports over as is apart from the placeholders; only the DDL below changes:

    CREATE TABLE endpoints (
        id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        url        TEXT NOT NULL UNIQUE,
        name       TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE TABLE check_results (
        id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        endpoint_id      BIGINT NOT NULL REFERENCES endpoints(id) ON DELETE CASCADE,
        status           TEXT NOT NULL,
        status_code      INTEGER,
        response_time_ms NUMERIC,
        error            TEXT,
        checked_at       TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE INDEX idx_results_endpoint_time ON check_results (endpoint_id, checked_at DESC);

check_results is append only, so partition it monthly on checked_at once the
volume justifies it.
"""
