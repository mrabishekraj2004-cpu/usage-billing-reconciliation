"""Create a custom-format PostgreSQL backup without putting credentials in argv."""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit


def postgres_environment():
    raw_url = os.environ.get("DATABASE_URL", "")
    parts = urlsplit(raw_url)
    if parts.scheme not in {"postgres", "postgresql"} or not parts.hostname:
        raise SystemExit("DATABASE_URL must be a PostgreSQL URL")
    database = unquote(parts.path.lstrip("/").split("/", 1)[0])
    username = unquote(parts.username or "")
    if not database or not username:
        raise SystemExit("DATABASE_URL must include a database and user")
    query = parse_qs(parts.query)
    sslmode = query.get("sslmode", ["require" if parts.hostname not in {"localhost", "127.0.0.1"} else "disable"])[0]
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.update({
        "PGHOST": parts.hostname,
        "PGPORT": str(parts.port or 5432),
        "PGDATABASE": database,
        "PGUSER": username,
        "PGPASSWORD": unquote(parts.password or ""),
        "PGSSLMODE": sslmode,
        "PGCONNECT_TIMEOUT": "10",
    })
    return env


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-label", choices=("staging", "production"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    if os.environ.get("DATABASE_TARGET") != args.target_label:
        raise SystemExit("DATABASE_TARGET must match --target-label")
    tool = shutil.which("pg_dump")
    if not tool:
        raise SystemExit("pg_dump is required")
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = output_dir / f"{args.target_label}-{stamp}.dump"
    if output.exists():
        raise SystemExit("backup file already exists")
    env = postgres_environment()
    try:
        subprocess.run(
            [tool, "--format=custom", "--no-owner", "--no-privileges", "--file", str(output), "--dbname", env["PGDATABASE"]],
            env=env,
            check=True,
        )
        digest = sha256_file(output)
        output.with_suffix(output.suffix + ".sha256").write_text(
            f"{digest}  {output.name}\n", encoding="ascii"
        )
    except Exception:
        output.unlink(missing_ok=True)
        raise
    print(f"Backup created: {output.name}")
    print(f"SHA-256: {digest}")


if __name__ == "__main__":
    main()
