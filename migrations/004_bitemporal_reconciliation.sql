-- Preserve transaction time beside existing business valid-time columns. Existing
-- rows begin retained history at this migration's transaction time.
ALTER TABLE accounts ADD COLUMN recorded_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE usage_events ADD COLUMN recorded_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE pricing_versions
    ADD COLUMN recorded_at timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN supersedes_rate_id text;
ALTER TABLE issued_invoice_lines ADD COLUMN recorded_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX usage_events_account_recorded_at ON usage_events(account_id, recorded_at);
CREATE INDEX pricing_versions_account_recorded_at ON pricing_versions(account_id, recorded_at);

-- Retain corrected effective-dated prices as immutable system-time revisions.
-- Ambiguous active intervals fail closed in the resolver; a correction explicitly
-- supersedes one earlier row and cannot cross tenant boundaries.
DO $$
DECLARE c record;
BEGIN
    FOR c IN
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'pricing_versions'::regclass
          AND contype IN ('u', 'x')
          AND pg_get_constraintdef(oid) ILIKE '%effective_from%'
    LOOP
        EXECUTE format('ALTER TABLE pricing_versions DROP CONSTRAINT %I', c.conname);
    END LOOP;
END $$;

ALTER TABLE pricing_versions
    ADD CONSTRAINT pricing_versions_rate_account_unique UNIQUE(rate_id, account_id),
    ADD CONSTRAINT pricing_versions_no_self_supersession CHECK (supersedes_rate_id IS NULL OR supersedes_rate_id <> rate_id),
    ADD CONSTRAINT pricing_versions_supersedes_unique UNIQUE(supersedes_rate_id),
    ADD CONSTRAINT pricing_versions_supersedes_same_account_fk
        FOREIGN KEY(supersedes_rate_id, account_id) REFERENCES pricing_versions(rate_id, account_id),
    ADD CONSTRAINT pricing_versions_root_no_overlap
        EXCLUDE USING gist(account_id WITH =, meter WITH =, currency WITH =,
            tstzrange(effective_from,effective_to,'[)') WITH &&)
        WHERE (supersedes_rate_id IS NULL);
CREATE INDEX invoice_lines_account_recorded_at ON issued_invoice_lines(account_id, recorded_at);

ALTER TABLE issued_invoice_lines
    ADD CONSTRAINT issued_invoice_lines_line_account_unique UNIQUE(line_pk, account_id);

CREATE TABLE reconciliation_runs (
    run_id text PRIMARY KEY,
    account_id text NOT NULL REFERENCES accounts(account_id),
    issuer text NOT NULL,
    invoice_id text NOT NULL,
    as_known_at timestamptz NOT NULL,
    input_digest text NOT NULL,
    totals jsonb NOT NULL CHECK (jsonb_typeof(totals) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(run_id, account_id),
    UNIQUE(account_id, issuer, invoice_id, as_known_at, input_digest)
);

CREATE TABLE reconciliation_run_lines (
    run_id text NOT NULL,
    account_id text NOT NULL REFERENCES accounts(account_id),
    line_pk text NOT NULL,
    status text NOT NULL CHECK (status IN (
        'matched','wrong_rate','blocked_missing_event','blocked_mismatch',
        'blocked_missing_rate','blocked_ambiguous_rate','blocked_missing_account'
    )),
    selected_rate_id text,
    billed_minor bigint NOT NULL,
    expected_minor bigint,
    difference_minor bigint,
    input_digest text NOT NULL,
    PRIMARY KEY(run_id, line_pk),
    FOREIGN KEY(run_id, account_id) REFERENCES reconciliation_runs(run_id, account_id),
    FOREIGN KEY(line_pk, account_id) REFERENCES issued_invoice_lines(line_pk, account_id),
    FOREIGN KEY(selected_rate_id, account_id) REFERENCES pricing_versions(rate_id, account_id)
);

CREATE TRIGGER reconciliation_runs_immutable
    BEFORE UPDATE OR DELETE ON reconciliation_runs
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER reconciliation_run_lines_immutable
    BEFORE UPDATE OR DELETE ON reconciliation_run_lines
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

INSERT INTO schema_migrations(version) VALUES ('004_bitemporal_reconciliation');
