-- ERIC daily row-count history (counts only). Creates two monitoring tables. Nothing else in the database is touched.
--   dbo.ERIC_ROW_COUNT_RUN    one row per daily run
--   dbo.ERIC_ROW_COUNT_TABLE  one row per table per run
-- Run it in DEV first, then in PROD only after Amaan's explicit yes. It is safe to run twice (each step checks first).
-- Times are local MST, as the team rule says. No GRANT lines: the writer is the ETL login already on the VM
-- (see docs/row-counts.md, "SQL history").

IF OBJECT_ID(N'dbo.ERIC_ROW_COUNT_RUN', N'U') IS NULL
CREATE TABLE dbo.ERIC_ROW_COUNT_RUN (
    run_key           VARCHAR(20)  NOT NULL CONSTRAINT PK_ERIC_ROW_COUNT_RUN PRIMARY KEY,  -- start time, e.g. 20261218T120000
    run_day           DATE         NOT NULL,
    started_at        DATETIME2(0) NOT NULL,
    ended_at          DATETIME2(0) NOT NULL,
    tables_total      INT          NOT NULL,
    tables_ok         INT          NOT NULL,
    tables_mismatch   INT          NOT NULL,
    tables_error      INT          NOT NULL,
    tables_not_final  INT          NOT NULL,
    files_counted     INT          NOT NULL,  -- files read from the share in this run
    files_from_cache  INT          NOT NULL,  -- files whose count came from the cache (checks, all passes)
    exit_code         TINYINT      NOT NULL   -- 0 all match, 1 a table differs or is not final
);

IF OBJECT_ID(N'dbo.ERIC_ROW_COUNT_TABLE', N'U') IS NULL
CREATE TABLE dbo.ERIC_ROW_COUNT_TABLE (
    run_key         VARCHAR(20)    NOT NULL,
    run_day         DATE           NOT NULL,
    table_token     VARCHAR(128)   NOT NULL,
    prod_table      VARCHAR(128)   NOT NULL,
    result          VARCHAR(16)    NOT NULL,   -- OK, MISMATCH, ERROR, NOT FINAL
    sftp_files      INT            NOT NULL,
    sftp_rows       BIGINT         NOT NULL,
    registry_rows   BIGINT         NOT NULL,
    audit_rows      BIGINT         NOT NULL,
    registry_final  BIGINT         NULL,
    prod_rows       BIGINT         NULL,
    key_source      VARCHAR(32)    NULL,
    reason_count    INT            NOT NULL,
    reasons         NVARCHAR(4000) NULL,       -- file names and error kinds only, never key or patient values
    CONSTRAINT PK_ERIC_ROW_COUNT_TABLE PRIMARY KEY (run_key, table_token),
    CONSTRAINT FK_ERIC_ROW_COUNT_TABLE_RUN FOREIGN KEY (run_key) REFERENCES dbo.ERIC_ROW_COUNT_RUN (run_key)
);

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = N'IX_ERIC_ROW_COUNT_TABLE_token_day' AND object_id = OBJECT_ID(N'dbo.ERIC_ROW_COUNT_TABLE')
)
CREATE INDEX IX_ERIC_ROW_COUNT_TABLE_token_day ON dbo.ERIC_ROW_COUNT_TABLE (table_token, run_day);
