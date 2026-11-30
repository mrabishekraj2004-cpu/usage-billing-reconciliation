-- Tenant-scoped signed webhook subscriptions and durable delivery attempts.
CREATE TABLE webhook_subscriptions (
    subscription_id text PRIMARY KEY,
    account_id text NOT NULL REFERENCES accounts(account_id),
    endpoint_url text NOT NULL CHECK(endpoint_url ~ '^https://'),
    event_types text[] NOT NULL CHECK(cardinality(event_types) BETWEEN 1 AND 2),
    enabled boolean NOT NULL DEFAULT true,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(subscription_id,account_id),
    UNIQUE(account_id,endpoint_url),
    CHECK(array_position(event_types,NULL) IS NULL),
    CHECK(event_types <@ ARRAY[
        'billing.adjustment.approved.v1','billing.adjustment.rejected.v1'
    ]::text[])
);
CREATE INDEX webhook_subscriptions_account_enabled
    ON webhook_subscriptions(account_id,enabled);

CREATE TABLE webhook_delivery_jobs (
    delivery_id text PRIMARY KEY,
    account_id text NOT NULL,
    subscription_id text NOT NULL,
    event_id text NOT NULL,
    event_type text NOT NULL CHECK(event_type IN (
        'billing.adjustment.approved.v1','billing.adjustment.rejected.v1'
    )),
    payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
    payload_digest text NOT NULL,
    status text NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','processing','retry_wait','succeeded','dead_letter')),
    attempt_count smallint NOT NULL DEFAULT 0 CHECK(attempt_count BETWEEN 0 AND 5),
    max_attempts smallint NOT NULL DEFAULT 5 CHECK(max_attempts=5),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_owner text,
    lease_expires_at timestamptz,
    response_status smallint,
    last_error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE(account_id,subscription_id,event_id),
    FOREIGN KEY(subscription_id,account_id)
        REFERENCES webhook_subscriptions(subscription_id,account_id),
    CHECK((status='processing' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR status <> 'processing')
);
CREATE INDEX webhook_delivery_due
    ON webhook_delivery_jobs(status,available_at,created_at)
    WHERE status IN ('queued','retry_wait','processing');

CREATE OR REPLACE FUNCTION guard_webhook_subscription_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.subscription_id IS DISTINCT FROM OLD.subscription_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.endpoint_url IS DISTINCT FROM OLD.endpoint_url
       OR NEW.event_types IS DISTINCT FROM OLD.event_types
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'webhook subscription identity is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER webhook_subscriptions_guard_update
    BEFORE UPDATE ON webhook_subscriptions
    FOR EACH ROW EXECUTE FUNCTION guard_webhook_subscription_update();
CREATE TRIGGER webhook_subscriptions_no_delete
    BEFORE DELETE ON webhook_subscriptions
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

CREATE OR REPLACE FUNCTION guard_webhook_delivery_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.delivery_id IS DISTINCT FROM OLD.delivery_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.subscription_id IS DISTINCT FROM OLD.subscription_id
       OR NEW.event_id IS DISTINCT FROM OLD.event_id
       OR NEW.event_type IS DISTINCT FROM OLD.event_type
       OR NEW.payload IS DISTINCT FROM OLD.payload
       OR NEW.payload_digest IS DISTINCT FROM OLD.payload_digest
       OR NEW.max_attempts IS DISTINCT FROM OLD.max_attempts
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'webhook delivery identity and payload are immutable';
    END IF;
    IF OLD.status IN ('succeeded','dead_letter') AND NEW.status IS DISTINCT FROM OLD.status THEN
        RAISE EXCEPTION 'terminal webhook delivery status is immutable';
    END IF;
    IF NEW.attempt_count < OLD.attempt_count THEN
        RAISE EXCEPTION 'webhook delivery attempts cannot decrease';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER webhook_delivery_jobs_guard_update
    BEFORE UPDATE ON webhook_delivery_jobs
    FOR EACH ROW EXECUTE FUNCTION guard_webhook_delivery_update();
CREATE TRIGGER webhook_delivery_jobs_no_delete
    BEFORE DELETE ON webhook_delivery_jobs
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

INSERT INTO schema_migrations(version) VALUES ('008_signed_webhooks');
