-- Durable tenant-scoped job queue with transactional outbox/inbox and retry history.
CREATE TABLE pipeline_jobs (
    job_id text PRIMARY KEY,
    account_id text NOT NULL REFERENCES accounts(account_id),
    requested_by text NOT NULL,
    job_type text NOT NULL CHECK(job_type IN ('import_batch','reconcile_invoice')),
    idempotency_key text NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 200),
    payload_digest text NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    status text NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','processing','retry_wait','succeeded','dead_letter')),
    attempt_count integer NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    max_attempts integer NOT NULL DEFAULT 5 CHECK(max_attempts BETWEEN 1 AND 10),
    checkpoint_index integer NOT NULL DEFAULT 0 CHECK(checkpoint_index >= 0),
    checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(checkpoint)='object'),
    result jsonb CHECK(result IS NULL OR jsonb_typeof(result)='object'),
    last_error_code text,
    lease_owner text,
    lease_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    completed_at timestamptz,
    UNIQUE(account_id,idempotency_key),
    UNIQUE(job_id,account_id),
    CHECK((status='processing' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
       OR status <> 'processing')
);
CREATE INDEX pipeline_jobs_due ON pipeline_jobs(status,created_at)
    WHERE status IN ('queued','retry_wait','processing');

CREATE TABLE pipeline_outbox (
    event_id text PRIMARY KEY,
    account_id text NOT NULL,
    job_id text NOT NULL,
    event_type text NOT NULL CHECK(event_type='billing.job.ready'),
    payload_digest text NOT NULL,
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    attempt_count integer NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_owner text,
    lease_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    UNIQUE(event_id,account_id),
    FOREIGN KEY(job_id,account_id) REFERENCES pipeline_jobs(job_id,account_id)
);
CREATE INDEX pipeline_outbox_due ON pipeline_outbox(available_at,created_at)
    WHERE published_at IS NULL;

CREATE TABLE pipeline_inbox (
    consumer_name text NOT NULL,
    event_id text NOT NULL,
    account_id text NOT NULL,
    job_id text NOT NULL,
    status text NOT NULL CHECK(status IN ('received','processing','completed','failed')),
    received_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    result_digest text,
    PRIMARY KEY(consumer_name,event_id),
    FOREIGN KEY(event_id,account_id) REFERENCES pipeline_outbox(event_id,account_id),
    FOREIGN KEY(job_id,account_id) REFERENCES pipeline_jobs(job_id,account_id)
);
CREATE INDEX pipeline_inbox_job ON pipeline_inbox(account_id,job_id);

CREATE TABLE pipeline_dead_letters (
    job_id text NOT NULL,
    account_id text NOT NULL,
    event_id text NOT NULL,
    error_code text NOT NULL,
    attempt_count integer NOT NULL CHECK(attempt_count > 0),
    payload_digest text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(job_id,account_id),
    FOREIGN KEY(job_id,account_id) REFERENCES pipeline_jobs(job_id,account_id),
    FOREIGN KEY(event_id,account_id) REFERENCES pipeline_outbox(event_id,account_id)
);

CREATE OR REPLACE FUNCTION guard_pipeline_job_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.job_id IS DISTINCT FROM OLD.job_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.requested_by IS DISTINCT FROM OLD.requested_by
       OR NEW.job_type IS DISTINCT FROM OLD.job_type
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
       OR NEW.payload_digest IS DISTINCT FROM OLD.payload_digest
       OR NEW.payload IS DISTINCT FROM OLD.payload
       OR NEW.max_attempts IS DISTINCT FROM OLD.max_attempts
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'pipeline job identity and payload are immutable';
    END IF;
    IF OLD.status IN ('succeeded','dead_letter') AND NEW.status IS DISTINCT FROM OLD.status THEN
        RAISE EXCEPTION 'terminal pipeline job status is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER pipeline_jobs_guard_update BEFORE UPDATE ON pipeline_jobs
    FOR EACH ROW EXECUTE FUNCTION guard_pipeline_job_update();
CREATE TRIGGER pipeline_jobs_no_delete BEFORE DELETE ON pipeline_jobs
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

CREATE OR REPLACE FUNCTION guard_pipeline_outbox_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.event_id IS DISTINCT FROM OLD.event_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.job_id IS DISTINCT FROM OLD.job_id
       OR NEW.event_type IS DISTINCT FROM OLD.event_type
       OR NEW.payload_digest IS DISTINCT FROM OLD.payload_digest
       OR NEW.payload IS DISTINCT FROM OLD.payload
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'pipeline outbox event content is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER pipeline_outbox_guard_update BEFORE UPDATE ON pipeline_outbox
    FOR EACH ROW EXECUTE FUNCTION guard_pipeline_outbox_update();
CREATE TRIGGER pipeline_outbox_no_delete BEFORE DELETE ON pipeline_outbox
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

CREATE OR REPLACE FUNCTION guard_pipeline_inbox_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.consumer_name IS DISTINCT FROM OLD.consumer_name
       OR NEW.event_id IS DISTINCT FROM OLD.event_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.job_id IS DISTINCT FROM OLD.job_id
       OR NEW.received_at IS DISTINCT FROM OLD.received_at THEN
        RAISE EXCEPTION 'pipeline inbox identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER pipeline_inbox_guard_update BEFORE UPDATE ON pipeline_inbox
    FOR EACH ROW EXECUTE FUNCTION guard_pipeline_inbox_update();
CREATE TRIGGER pipeline_inbox_no_delete BEFORE DELETE ON pipeline_inbox
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER pipeline_dead_letters_immutable BEFORE UPDATE OR DELETE ON pipeline_dead_letters
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

INSERT INTO schema_migrations(version) VALUES ('006_async_pipeline');
