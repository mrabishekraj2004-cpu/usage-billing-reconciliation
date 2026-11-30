"""Restore a verified PostgreSQL archive into an isolated target database."""
import argparse
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from scripts.backup_database import postgres_environment


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-label", choices=("staging", "recovery"), required=True)
    parser.add_argument("--confirm-target", required=True)
    parser.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args()

    if args.confirm_target != args.target_label:
        raise SystemExit("--confirm-target must exactly match --target-label")
    if os.environ.get("DATABASE_TARGET") != args.target_label:
        raise SystemExit("DATABASE_TARGET must match --target-label")
    if not args.backup.is_file():
        raise SystemExit("backup file does not exist")
    checksum_path = args.backup.with_suffix(args.backup.suffix + ".sha256")
    if not checksum_path.is_file():
        raise SystemExit("backup checksum sidecar does not exist")
    expected = checksum_path.read_text(encoding="ascii").split()[0]
    actual = sha256_file(args.backup)
    if expected != actual:
        raise SystemExit("backup checksum mismatch")

    pg_restore = shutil.which("pg_restore")
    if not pg_restore:
        raise SystemExit("pg_restore is required")
    env = postgres_environment()
    subprocess.run(
        [pg_restore, "--list", str(args.backup)],
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    print(f"Validated archive for {args.target_label}; restoring in one transaction.")
    subprocess.run(
        [
            pg_restore,
            "--exit-on-error",
            "--single-transaction",
            "--no-owner",
            "--no-privileges",
            "--dbname",
            env["PGDATABASE"],
            str(args.backup),
        ],
        env=env,
        check=True,
    )
    print("Restore completed.")


if __name__ == "__main__":
    main()
