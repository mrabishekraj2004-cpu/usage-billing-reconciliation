-- Add tenant ownership to the adjustment projection and backfill it from
-- the immutable invoice line before enforcing the new composite relationship.
DROP TRIGGER IF EXISTS approved_adjustments_immutable ON approved_adjustments;
ALTER TABLE approved_adjustments ADD COLUMN account_id text;
UPDATE approved_adjustments AS adjustment
SET account_id=line.account_id
FROM adjustment_proposals AS proposal
JOIN findings AS finding ON finding.finding_id=proposal.finding_id
JOIN issued_invoice_lines AS line ON line.line_pk=finding.line_pk
WHERE adjustment.proposal_id=proposal.proposal_id;
ALTER TABLE approved_adjustments ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE approved_adjustments
    ADD CONSTRAINT approved_adjustments_account_fk
        FOREIGN KEY(account_id) REFERENCES accounts(account_id),
    ADD CONSTRAINT approved_adjustments_adjustment_account_unique
        UNIQUE(adjustment_id,account_id),
    ADD CONSTRAINT approved_adjustments_journal_amount_check
        CHECK(amount_minor <> 0 AND amount_minor::numeric > -9223372036854775808::numeric);
CREATE TRIGGER approved_adjustments_immutable BEFORE UPDATE OR DELETE ON approved_adjustments
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

CREATE TABLE ledger_account_definitions (
    account_code text PRIMARY KEY,
    description text NOT NULL,
    normal_balance text NOT NULL CHECK(normal_balance IN ('debit','credit'))
);
INSERT INTO ledger_account_definitions(account_code,description,normal_balance) VALUES
    ('accounts_receivable','Amounts due from customers','debit'),
    ('billing_adjustment_revenue','Positive billing corrections','credit'),
    ('revenue_adjustments','Credits and revenue reductions','debit');

CREATE TABLE ledger_periods (
    period_id text PRIMARY KEY,
    account_id text NOT NULL REFERENCES accounts(account_id),
    period_start date NOT NULL,
    period_end date NOT NULL,
    status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed')),
    opened_by text NOT NULL,
    opened_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    CHECK(period_end > period_start),
    CHECK((status='open' AND closed_at IS NULL) OR (status='closed' AND closed_at IS NOT NULL)),
    UNIQUE(account_id,period_start),
    UNIQUE(period_id,account_id),
    EXCLUDE USING gist(account_id WITH =, daterange(period_start,period_end,'[)') WITH &&)
);

CREATE TABLE ledger_period_events (
    event_id text PRIMARY KEY,
    period_id text NOT NULL,
    account_id text NOT NULL,
    action text NOT NULL CHECK(action='closed'),
    actor text NOT NULL,
    request_key text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(period_id,action),
    FOREIGN KEY(period_id,account_id) REFERENCES ledger_periods(period_id,account_id)
);

CREATE OR REPLACE FUNCTION guard_ledger_period_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.period_id <> OLD.period_id
       OR NEW.account_id <> OLD.account_id
       OR NEW.period_start <> OLD.period_start
       OR NEW.period_end <> OLD.period_end
       OR NEW.opened_by <> OLD.opened_by
       OR NEW.opened_at <> OLD.opened_at THEN
        RAISE EXCEPTION 'accounting period identity is immutable';
    END IF;
    IF OLD.status <> 'open' OR NEW.status <> 'closed' OR NEW.closed_at IS NULL THEN
        RAISE EXCEPTION 'accounting periods may only transition once from open to closed';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assert_ledger_period_close_event() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status='closed' AND NOT EXISTS (
        SELECT 1 FROM ledger_period_events
         WHERE period_id=NEW.period_id AND account_id=NEW.account_id AND action='closed'
    ) THEN
        RAISE EXCEPTION 'closed accounting period % requires an immutable close event', NEW.period_id;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ledger_period_close_requires_event
    AFTER UPDATE ON ledger_periods
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION assert_ledger_period_close_event();

CREATE TABLE ledger_transactions (
    transaction_id text PRIMARY KEY,
    account_id text NOT NULL REFERENCES accounts(account_id),
    period_id text NOT NULL,
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    economic_effect_key text NOT NULL,
    adjustment_id text,
    reversal_of text,
    request_key text NOT NULL UNIQUE,
    posted_at timestamptz NOT NULL DEFAULT now(),
    CHECK((adjustment_id IS NOT NULL) <> (reversal_of IS NOT NULL)),
    UNIQUE(transaction_id,account_id),
    UNIQUE(account_id,economic_effect_key),
    UNIQUE(adjustment_id),
    UNIQUE(reversal_of),
    FOREIGN KEY(period_id,account_id) REFERENCES ledger_periods(period_id,account_id),
    FOREIGN KEY(adjustment_id,account_id) REFERENCES approved_adjustments(adjustment_id,account_id),
    FOREIGN KEY(reversal_of,account_id) REFERENCES ledger_transactions(transaction_id,account_id)
);

CREATE TABLE ledger_postings (
    transaction_id text NOT NULL,
    line_no integer NOT NULL CHECK(line_no > 0),
    account_id text NOT NULL,
    account_code text NOT NULL REFERENCES ledger_account_definitions(account_code),
    debit_minor bigint NOT NULL DEFAULT 0 CHECK(debit_minor >= 0),
    credit_minor bigint NOT NULL DEFAULT 0 CHECK(credit_minor >= 0),
    CHECK((debit_minor > 0 AND credit_minor = 0) OR (debit_minor = 0 AND credit_minor > 0)),
    PRIMARY KEY(transaction_id,line_no),
    FOREIGN KEY(transaction_id,account_id) REFERENCES ledger_transactions(transaction_id,account_id)
);

-- Backfill the new journal from already approved adjustments without modifying
-- the old adjustment facts. Historical periods are initially open for review.
WITH periods AS (
    SELECT DISTINCT line.account_id,
           date_trunc('month', line.issued_at AT TIME ZONE 'UTC')::date AS period_start
    FROM approved_adjustments AS adjustment
    JOIN adjustment_proposals AS proposal ON proposal.proposal_id=adjustment.proposal_id
    JOIN findings AS finding ON finding.finding_id=proposal.finding_id
    JOIN issued_invoice_lines AS line ON line.line_pk=finding.line_pk
)
INSERT INTO ledger_periods(period_id,account_id,period_start,period_end,opened_by)
SELECT 'period_' || md5(account_id || '|' || period_start::text),
       account_id, period_start, (period_start + interval '1 month')::date, 'migration:phase5'
FROM periods
ON CONFLICT(account_id,period_start) DO NOTHING;

INSERT INTO ledger_transactions
    (transaction_id,account_id,period_id,currency,economic_effect_key,adjustment_id,reversal_of,request_key,posted_at)
SELECT 'txn_' || md5(adjustment.adjustment_id),
       adjustment.account_id,
       period.period_id,
       adjustment.currency,
       'approved-adjustment:' || adjustment.adjustment_id,
       adjustment.adjustment_id,
       NULL,
       'approval:' || decision.decision_id,
       adjustment.created_at
FROM approved_adjustments AS adjustment
JOIN approval_records AS decision ON decision.decision_id=adjustment.decision_id
JOIN adjustment_proposals AS proposal ON proposal.proposal_id=adjustment.proposal_id
JOIN findings AS finding ON finding.finding_id=proposal.finding_id
JOIN issued_invoice_lines AS line ON line.line_pk=finding.line_pk
JOIN ledger_periods AS period
  ON period.account_id=line.account_id
 AND period.period_start=date_trunc('month', line.issued_at AT TIME ZONE 'UTC')::date;

INSERT INTO ledger_postings(transaction_id,line_no,account_id,account_code,debit_minor,credit_minor)
SELECT transaction.transaction_id, 1, adjustment.account_id,
       CASE WHEN adjustment.amount_minor < 0 THEN 'revenue_adjustments' ELSE 'accounts_receivable' END,
       abs(adjustment.amount_minor), 0
FROM approved_adjustments AS adjustment
JOIN ledger_transactions AS transaction ON transaction.adjustment_id=adjustment.adjustment_id
UNION ALL
SELECT transaction.transaction_id, 2, adjustment.account_id,
       CASE WHEN adjustment.amount_minor < 0 THEN 'accounts_receivable' ELSE 'billing_adjustment_revenue' END,
       0, abs(adjustment.amount_minor)
FROM approved_adjustments AS adjustment
JOIN ledger_transactions AS transaction ON transaction.adjustment_id=adjustment.adjustment_id;

CREATE OR REPLACE FUNCTION assert_ledger_transaction_balanced() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    target_id text;
    posting_count integer;
    debit_total numeric;
    credit_total numeric;
BEGIN
    target_id := COALESCE(NEW.transaction_id, OLD.transaction_id);
    SELECT count(*), COALESCE(sum(debit_minor),0), COALESCE(sum(credit_minor),0)
      INTO posting_count, debit_total, credit_total
      FROM ledger_postings
     WHERE transaction_id=target_id;
    IF posting_count < 2 OR debit_total <= 0 OR debit_total <> credit_total THEN
        RAISE EXCEPTION 'journal transaction % is not a balanced double-entry posting', target_id;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ledger_transaction_balance_on_header
    AFTER INSERT ON ledger_transactions
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION assert_ledger_transaction_balanced();
CREATE CONSTRAINT TRIGGER ledger_transaction_balance_on_posting
    AFTER INSERT ON ledger_postings
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION assert_ledger_transaction_balanced();

CREATE TRIGGER ledger_transactions_immutable BEFORE UPDATE OR DELETE ON ledger_transactions
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER ledger_postings_immutable BEFORE UPDATE OR DELETE ON ledger_postings
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER ledger_account_definitions_immutable BEFORE UPDATE OR DELETE ON ledger_account_definitions
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER ledger_period_events_immutable BEFORE UPDATE OR DELETE ON ledger_period_events
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER ledger_periods_close_only BEFORE UPDATE ON ledger_periods
    FOR EACH ROW EXECUTE FUNCTION guard_ledger_period_update();
CREATE TRIGGER ledger_periods_no_delete BEFORE DELETE ON ledger_periods
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

INSERT INTO schema_migrations(version) VALUES ('005_double_entry_journal');
