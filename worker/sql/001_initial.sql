-- PostgreSQL. Первая миграция для хранения входов и обмена между агентами.
-- Источники и сформированные карты хранятся файлами, в БД остаются версии и ссылки.
BEGIN;

CREATE TABLE dataset_versions (
    dataset_version text PRIMARY KEY CHECK (dataset_version ~ '^[0-9a-f]{64}$'),
    part_id text NOT NULL,
    job jsonb NOT NULL CHECK (jsonb_typeof(job) = 'object'),
    UNIQUE (dataset_version, part_id)
);

CREATE TABLE dataset_files (
    dataset_version text NOT NULL REFERENCES dataset_versions,
    file_id text NOT NULL,
    relative_path text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (dataset_version, file_id),
    UNIQUE (dataset_version, relative_path)
);

CREATE TABLE runs (
    run_id uuid PRIMARY KEY,
    part_id text NOT NULL,
    revision text NOT NULL,
    dataset_version text NOT NULL,
    as_of timestamptz NOT NULL,
    parent_run_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, part_id),
    FOREIGN KEY (dataset_version, part_id) REFERENCES dataset_versions (dataset_version, part_id),
    FOREIGN KEY (parent_run_id, part_id) REFERENCES runs (run_id, part_id),
    CHECK (parent_run_id IS DISTINCT FROM run_id)
);

-- request/response хранят JSON по моделям входа/выхода соответствующего агента.
CREATE TABLE agent_exchanges (
    run_id uuid NOT NULL REFERENCES runs,
    agent_no smallint NOT NULL CHECK (agent_no BETWEEN 1 AND 6),
    attempt integer NOT NULL CHECK (attempt > 0),
    request jsonb NOT NULL CHECK (jsonb_typeof(request) = 'object'),
    response jsonb CHECK (jsonb_typeof(response) = 'object'),
    error_message text,
    CHECK (response IS NULL OR error_message IS NULL),
    PRIMARY KEY (run_id, agent_no, attempt)
);

CREATE TABLE output_files (
    run_id uuid NOT NULL REFERENCES runs,
    artifact_id text NOT NULL,
    relative_path text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (run_id, artifact_id),
    UNIQUE (run_id, relative_path)
);

COMMIT;
