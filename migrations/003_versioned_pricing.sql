-- Versioned price contracts. Legacy pricing rows receive unit model version 1.
ALTER TABLE accounts DROP CONSTRAINT accounts_currency_check;
ALTER TABLE accounts
    ADD CONSTRAINT accounts_currency_code_check CHECK (currency ~ '^[A-Z]{3}$');

ALTER TABLE pricing_versions DROP CONSTRAINT pricing_versions_currency_check;
ALTER TABLE pricing_versions
    ADD CONSTRAINT pricing_versions_currency_code_check CHECK (currency ~ '^[A-Z]{3}$');
ALTER TABLE pricing_versions
    ADD COLUMN pricing_model text NOT NULL DEFAULT 'unit',
    ADD COLUMN model_version integer NOT NULL DEFAULT 1,
    ADD COLUMN pricing_terms jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE pricing_versions
    ADD CONSTRAINT pricing_versions_model_check
        CHECK (pricing_model IN ('unit','tiered','volume','allowance','package','commitment')),
    ADD CONSTRAINT pricing_versions_model_version_check CHECK (model_version >= 1),
    ADD CONSTRAINT pricing_versions_terms_object_check CHECK (jsonb_typeof(pricing_terms) = 'object');

ALTER TABLE issued_invoice_lines DROP CONSTRAINT issued_invoice_lines_currency_check;
ALTER TABLE issued_invoice_lines
    ADD CONSTRAINT issued_invoice_lines_currency_code_check CHECK (currency ~ '^[A-Z]{3}$');

INSERT INTO schema_migrations(version) VALUES ('003_versioned_pricing');
