-- Pricing rows belong to one billing account, never to a shared plan.
-- Refuse an ambiguous backfill instead of silently sharing rates across accounts.
DROP TRIGGER IF EXISTS pricing_versions_immutable ON pricing_versions;
ALTER TABLE pricing_versions ADD COLUMN account_id text;

DO $$
BEGIN
    IF EXISTS (
        SELECT p.rate_id
        FROM pricing_versions AS p
        LEFT JOIN accounts AS a ON a.plan_id=p.plan_id
        GROUP BY p.rate_id
        HAVING count(a.account_id) <> 1
    ) THEN
        RAISE EXCEPTION 'Cannot assign legacy shared pricing safely; each existing pricing row must map to exactly one account';
    END IF;
END $$;

UPDATE pricing_versions AS p
SET account_id=a.account_id
FROM accounts AS a
WHERE a.plan_id=p.plan_id;

ALTER TABLE pricing_versions ALTER COLUMN account_id SET NOT NULL;
ALTER TABLE pricing_versions
    ADD CONSTRAINT pricing_versions_account_fk FOREIGN KEY(account_id) REFERENCES accounts(account_id);

DO $$
DECLARE existing_constraint record;
BEGIN
    FOR existing_constraint IN
        SELECT DISTINCT constraint_row.conname
        FROM pg_constraint AS constraint_row
        CROSS JOIN LATERAL unnest(constraint_row.conkey) AS key_column(attnum)
        JOIN pg_attribute AS column_row
          ON column_row.attrelid=constraint_row.conrelid AND column_row.attnum=key_column.attnum
        WHERE constraint_row.conrelid='pricing_versions'::regclass
          AND constraint_row.contype IN ('u','x')
          AND column_row.attname='plan_id'
    LOOP
        EXECUTE format('ALTER TABLE pricing_versions DROP CONSTRAINT %I', existing_constraint.conname);
    END LOOP;
END $$;

ALTER TABLE pricing_versions DROP COLUMN plan_id;
ALTER TABLE pricing_versions
    ADD CONSTRAINT pricing_versions_account_rate_effective
    UNIQUE(account_id,meter,currency,effective_from);
ALTER TABLE pricing_versions
    ADD CONSTRAINT pricing_versions_account_no_overlap
    EXCLUDE USING gist(account_id WITH =, meter WITH =, currency WITH =,
        tstzrange(effective_from,effective_to,'[)') WITH &&);

-- Invoice IDs can contain lines for several accounts. Keep external line identity
-- unique within its account so each account can import its own scoped projection.
ALTER TABLE issued_invoice_lines
    DROP CONSTRAINT IF EXISTS issued_invoice_lines_issuer_invoice_id_external_line_id_key;
ALTER TABLE issued_invoice_lines
    ADD CONSTRAINT issued_invoice_lines_account_source_key
    UNIQUE(account_id,issuer,invoice_id,external_line_id);

CREATE TRIGGER pricing_versions_immutable BEFORE UPDATE OR DELETE ON pricing_versions
    FOR EACH ROW EXECUTE FUNCTION deny_immutable_change();

INSERT INTO schema_migrations(version) VALUES('002_account_owned_pricing');
