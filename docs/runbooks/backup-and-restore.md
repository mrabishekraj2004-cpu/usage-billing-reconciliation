# Backup and restore runbook

The current Neon Free plan does not support automated snapshot schedules, and this project has no snapshot or external backup destination configured. Choose approved encrypted storage or a paid plan before production traffic ([Neon plan details](https://neon.com/docs/introduction/plans#snapshots)).

## Backup

1. Use a direct PostgreSQL connection for the selected branch; set DATABASE_URL and DATABASE_TARGET in the operator's secret environment.
2. Run scripts/backup_database.py with a target label and an output directory mounted from encrypted storage.
3. Confirm the output includes a custom-format archive and SHA-256 sidecar. Store both in the same protected destination.
4. Apply the approved retention schedule and record the backup timestamp, branch, migration version, and operator. Do not record the connection URL or password.

Example: python -m scripts.backup_database --target-label production --output-dir /mnt/encrypted-billing-backups

## Restore drill

1. Create a fresh isolated Neon recovery branch or empty database. Do not restore over the live production database.
2. Set DATABASE_URL to the recovery target and DATABASE_TARGET=recovery in a temporary secret environment.
3. Run scripts/restore_database.py with target label and confirmation both set to recovery and point to the archive.
4. Check that the checksum matches, migrations are present, and the restored application can read synthetic fixtures.
5. Record elapsed restore time, any missing data, and the tested archive identifier; update RPO/RTO evidence.

The project has no approved encrypted backup destination, retention schedule, or completed restore drill yet. Never store database archives in the repository, build artifact, or an unencrypted shared folder.
