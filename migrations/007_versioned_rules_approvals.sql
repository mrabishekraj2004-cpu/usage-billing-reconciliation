-- Version reconciliation rules and approval policies; make workflow records tenant-scoped.
ALTER TABLE findings ADD COLUMN account_id text;
UPDATE findings f SET account_id=l.account_id
FROM issued_invoice_lines l WHERE l.line_pk=f.line_pk;
ALTER TABLE findings ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE findings ADD CONSTRAINT findings_finding_account_unique UNIQUE(finding_id,account_id);
ALTER TABLE findings ADD CONSTRAINT findings_line_account_fk
    FOREIGN KEY(line_pk,account_id) REFERENCES issued_invoice_lines(line_pk,account_id);

CREATE TABLE reconciliation_rule_versions (
    account_id text NOT NULL REFERENCES accounts(account_id),
    rule_code text NOT NULL,
    rule_version integer NOT NULL CHECK(rule_version > 0),
    config jsonb NOT NULL CHECK(jsonb_typeof(config)='object'),
    rule_digest text NOT NULL,
    effective_from timestamptz NOT NULL,
    effective_to timestamptz,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    supersedes_version integer,
    CHECK(effective_to IS NULL OR effective_to > effective_from),
    PRIMARY KEY(account_id,rule_code,rule_version),
    UNIQUE(account_id,rule_code,supersedes_version),
    FOREIGN KEY(account_id,rule_code,supersedes_version)
        REFERENCES reconciliation_rule_versions(account_id,rule_code,rule_version),
    EXCLUDE USING gist(account_id WITH =,rule_code WITH =,
        tstzrange(effective_from,effective_to,'[)') WITH &&)
        WHERE(supersedes_version IS NULL)
);

CREATE TABLE approval_policy_versions (
    account_id text NOT NULL REFERENCES accounts(account_id),
    currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
    policy_version integer NOT NULL CHECK(policy_version > 0),
    single_approval_limit_minor bigint NOT NULL CHECK(single_approval_limit_minor >= 0),
    high_value_required_approvals smallint NOT NULL CHECK(high_value_required_approvals BETWEEN 2 AND 5),
    escalation_after_seconds integer NOT NULL CHECK(escalation_after_seconds BETWEEN 60 AND 2592000),
    effective_from timestamptz NOT NULL,
    effective_to timestamptz,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    supersedes_version integer,
    CHECK(effective_to IS NULL OR effective_to > effective_from),
    PRIMARY KEY(account_id,currency,policy_version),
    UNIQUE(account_id,currency,supersedes_version),
    FOREIGN KEY(account_id,currency,supersedes_version)
        REFERENCES approval_policy_versions(account_id,currency,policy_version),
    EXCLUDE USING gist(account_id WITH =,currency WITH =,
        tstzrange(effective_from,effective_to,'[)') WITH &&)
        WHERE(supersedes_version IS NULL)
);

-- Baseline defaults are treated as system-known from the start of retained history.
INSERT INTO reconciliation_rule_versions
    (account_id,rule_code,rule_version,config,rule_digest,effective_from,recorded_at)
SELECT account_id,'WRONG_RATE',1,'{"minimum_difference_minor":1}'::jsonb,
       md5(account_id || '|WRONG_RATE|1|minimum_difference_minor=1'),
       '-infinity'::timestamptz,'-infinity'::timestamptz
FROM accounts;
INSERT INTO approval_policy_versions
    (account_id,currency,policy_version,single_approval_limit_minor,
     high_value_required_approvals,escalation_after_seconds,effective_from,recorded_at)
SELECT account_id,currency,1,100000,2,3600,'-infinity'::timestamptz,'-infinity'::timestamptz
FROM accounts;

ALTER TABLE findings
    ADD COLUMN rule_version integer NOT NULL DEFAULT 1,
    ADD COLUMN rule_digest text;
UPDATE findings f SET rule_digest=r.rule_digest
FROM reconciliation_rule_versions r
WHERE r.account_id=f.account_id AND r.rule_code=f.rule_code AND r.rule_version=1;
ALTER TABLE findings ALTER COLUMN rule_digest SET NOT NULL;

ALTER TABLE adjustment_proposals
    ADD COLUMN account_id text,
    ADD COLUMN created_by text,
    ADD COLUMN rule_version integer NOT NULL DEFAULT 1,
    ADD COLUMN rule_digest text;
UPDATE adjustment_proposals p
SET account_id=f.account_id,
    rule_version=f.rule_version,
    rule_digest=f.rule_digest,
    created_by=COALESCE(
        (SELECT a.actor FROM audit_entries a
          WHERE a.action='proposal_created' AND a.subject=p.proposal_id
          ORDER BY a.at LIMIT 1),
        'legacy:unknown'
    )
FROM findings f WHERE f.finding_id=p.finding_id;
ALTER TABLE adjustment_proposals
    ALTER COLUMN account_id SET NOT NULL,
    ALTER COLUMN created_by SET NOT NULL,
    ALTER COLUMN rule_digest SET NOT NULL,
    ADD CONSTRAINT adjustment_proposals_id_account_unique UNIQUE(proposal_id,account_id),
    ADD CONSTRAINT adjustment_proposals_finding_account_fk
        FOREIGN KEY(finding_id,account_id) REFERENCES findings(finding_id,account_id),
    ADD CONSTRAINT adjustment_proposals_account_fk
        FOREIGN KEY(account_id) REFERENCES accounts(account_id);

DROP TRIGGER IF EXISTS approval_records_immutable ON approval_records;
ALTER TABLE approval_records
    ADD COLUMN account_id text,
    ADD COLUMN approval_sequence integer,
    ADD COLUMN policy_version integer NOT NULL DEFAULT 1;
WITH sequenced AS (
    SELECT a.decision_id,p.account_id,
           row_number() OVER(PARTITION BY a.proposal_id ORDER BY a.decided_at,a.decision_id)::integer AS sequence
    FROM approval_records a
    JOIN adjustment_proposals p ON p.proposal_id=a.proposal_id
)
UPDATE approval_records a
SET account_id=s.account_id,approval_sequence=s.sequence
FROM sequenced s WHERE s.decision_id=a.decision_id;
ALTER TABLE approval_records
    ALTER COLUMN account_id SET NOT NULL,
    ALTER COLUMN approval_sequence SET NOT NULL,
    DROP CONSTRAINT approval_records_proposal_id_key,
    ADD CONSTRAINT approval_records_decision_account_unique UNIQUE(decision_id,account_id),
    ADD CONSTRAINT approval_records_proposal_sequence_unique UNIQUE(proposal_id,approval_sequence),
    ADD CONSTRAINT approval_records_proposal_account_fk
        FOREIGN KEY(proposal_id,account_id) REFERENCES adjustment_proposals(proposal_id,account_id),
    ADD CONSTRAINT approval_records_one_vote_per_reviewer UNIQUE(proposal_id,reviewer);
CREATE TRIGGER approval_records_immutable BEFORE UPDATE OR DELETE ON approval_records
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

CREATE OR REPLACE FUNCTION guard_adjustment_proposal_workflow_identity() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.proposal_id IS DISTINCT FROM OLD.proposal_id
       OR NEW.finding_id IS DISTINCT FROM OLD.finding_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.rule_version IS DISTINCT FROM OLD.rule_version
       OR NEW.rule_digest IS DISTINCT FROM OLD.rule_digest
       OR NEW.correction_key IS DISTINCT FROM OLD.correction_key
       OR NEW.correction_scope IS DISTINCT FROM OLD.correction_scope
       OR NEW.amount_minor IS DISTINCT FROM OLD.amount_minor
       OR NEW.currency IS DISTINCT FROM OLD.currency
       OR NEW.billed_minor IS DISTINCT FROM OLD.billed_minor
       OR NEW.expected_minor IS DISTINCT FROM OLD.expected_minor THEN
        RAISE EXCEPTION 'proposal identity and maker metadata are immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER adjustment_proposals_workflow_identity
    BEFORE UPDATE ON adjustment_proposals
    FOR EACH ROW EXECUTE FUNCTION guard_adjustment_proposal_workflow_identity();

ALTER TABLE approved_adjustments
    ADD CONSTRAINT approved_adjustments_proposal_account_fk
        FOREIGN KEY(proposal_id,account_id) REFERENCES adjustment_proposals(proposal_id,account_id),
    ADD CONSTRAINT approved_adjustments_decision_account_fk
        FOREIGN KEY(decision_id,account_id) REFERENCES approval_records(decision_id,account_id);

CREATE TABLE approval_tasks (
    proposal_id text PRIMARY KEY,
    account_id text NOT NULL,
    currency text NOT NULL,
    policy_version integer NOT NULL,
    required_approvals smallint NOT NULL CHECK(required_approvals BETWEEN 1 AND 5),
    maker_id text NOT NULL,
    status text NOT NULL CHECK(status IN ('pending','escalated','approved','rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    escalation_deadline timestamptz NOT NULL,
    escalated_at timestamptz,
    closed_at timestamptz,
    UNIQUE(proposal_id,account_id),
    FOREIGN KEY(proposal_id,account_id)
        REFERENCES adjustment_proposals(proposal_id,account_id),
    FOREIGN KEY(account_id,currency,policy_version)
        REFERENCES approval_policy_versions(account_id,currency,policy_version)
);
CREATE INDEX approval_tasks_inbox ON approval_tasks(account_id,status,escalation_deadline)
    WHERE status IN ('pending','escalated');

-- Preserve existing proposal/decision terminal state and attach its recorded policy.
INSERT INTO approval_tasks
    (proposal_id,account_id,currency,policy_version,required_approvals,maker_id,status,created_at,escalation_deadline,closed_at)
SELECT p.proposal_id,p.account_id,p.currency,policy.policy_version,
       CASE WHEN abs(p.amount_minor::numeric) > policy.single_approval_limit_minor
            THEN policy.high_value_required_approvals ELSE 1 END,
       p.created_by,
       CASE p.status WHEN 'approved' THEN 'approved' WHEN 'rejected' THEN 'rejected' ELSE 'pending' END,
       now(),now()+policy.escalation_after_seconds*interval '1 second',
       CASE WHEN p.status IN ('approved','rejected') THEN now() ELSE NULL END
FROM adjustment_proposals p
JOIN LATERAL (
    SELECT ap.* FROM approval_policy_versions ap
    WHERE ap.account_id=p.account_id AND ap.currency=p.currency
      AND ap.effective_from <= now() AND (ap.effective_to IS NULL OR now() < ap.effective_to)
    ORDER BY ap.policy_version DESC LIMIT 1
) policy ON true;

CREATE OR REPLACE FUNCTION seed_account_workflow_defaults() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO reconciliation_rule_versions
        (account_id,rule_code,rule_version,config,rule_digest,effective_from,recorded_at)
    VALUES(NEW.account_id,'WRONG_RATE',1,'{"minimum_difference_minor":1}'::jsonb,
           md5(NEW.account_id || '|WRONG_RATE|1|minimum_difference_minor=1'),'-infinity'::timestamptz,now())
    ON CONFLICT(account_id,rule_code,rule_version) DO NOTHING;
    INSERT INTO approval_policy_versions
        (account_id,currency,policy_version,single_approval_limit_minor,
         high_value_required_approvals,escalation_after_seconds,effective_from,recorded_at)
    VALUES(NEW.account_id,NEW.currency,1,100000,2,3600,now(),now())
    ON CONFLICT(account_id,currency,policy_version) DO NOTHING;
    RETURN NEW;
END $$;
CREATE TRIGGER accounts_seed_workflow_defaults AFTER INSERT ON accounts
    FOR EACH ROW EXECUTE FUNCTION seed_account_workflow_defaults();

CREATE OR REPLACE FUNCTION guard_workflow_task_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.proposal_id IS DISTINCT FROM OLD.proposal_id
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.currency IS DISTINCT FROM OLD.currency
       OR NEW.policy_version IS DISTINCT FROM OLD.policy_version
       OR NEW.required_approvals IS DISTINCT FROM OLD.required_approvals
       OR NEW.maker_id IS DISTINCT FROM OLD.maker_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at
       OR NEW.escalation_deadline IS DISTINCT FROM OLD.escalation_deadline THEN
        RAISE EXCEPTION 'approval task identity and policy are immutable';
    END IF;
    IF OLD.status IN ('approved','rejected') AND NEW.status IS DISTINCT FROM OLD.status THEN
        RAISE EXCEPTION 'terminal approval task status is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER approval_tasks_guard_update BEFORE UPDATE ON approval_tasks
    FOR EACH ROW EXECUTE FUNCTION guard_workflow_task_update();
CREATE TRIGGER approval_tasks_no_delete BEFORE DELETE ON approval_tasks
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

CREATE TRIGGER reconciliation_rule_versions_immutable
    BEFORE UPDATE OR DELETE ON reconciliation_rule_versions
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();
CREATE TRIGGER approval_policy_versions_immutable
    BEFORE UPDATE OR DELETE ON approval_policy_versions
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

INSERT INTO schema_migrations(version) VALUES ('007_versioned_rules_approvals');
