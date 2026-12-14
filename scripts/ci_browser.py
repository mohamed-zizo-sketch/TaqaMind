"""Run the synthetic browser fixture only on the marked disposable Linux CI database."""

import json
import os
import secrets
import sys
from pathlib import Path

from dotenv import dotenv_values

from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole

ORIGIN = "https://127.0.0.1:4199"


def prepare(root: Path) -> None:
    settings = dotenv_values(".env")
    if any(os.getenv(key) is not None for key in settings):
        raise RuntimeError("Refusing ambient database overrides")
    config = DatabaseConfig.from_env(role=DatabaseRole.APPLICATION, env_file=".env")
    if (config.host, config.port, config.database) != ("127.0.0.1", 55442, "taqamind"):
        raise RuntimeError("Refusing non-lab endpoint")
    with Database(config) as db, db.read_transaction() as conn:
        result = conn.exec_driver_sql("""
            SELECT current_setting('server_version_num'),inet_server_addr() = inet '127.0.0.1',
                   inet_server_port(),pg_shdescription.description
            FROM pg_database JOIN pg_shdescription ON pg_database.oid=pg_shdescription.objoid
            WHERE datname=current_database() AND classoid='pg_database'::regclass
        """).one()
        if tuple(result) != ("170012", True, 55442, "TaqaMind disposable DB-WP01 verification"):
            raise RuntimeError("Missing CI database marker")

    for service, roles in {
        "api": ("APP", "AUTH", "SCANNER"),
        "worker": ("WORKER",),
        "scanner": ("SCANNER",),
    }.items():
        keys = [
            "POSTGRES_HOST",
            "POSTGRES_DB",
            "POSTGRES_PORT",
            "DB_SCHEMA",
            "DB_POOL_SIZE",
            "DB_MAX_OVERFLOW",
            "DB_POOL_TIMEOUT",
            "DB_POOL_RECYCLE",
            "DB_CONNECT_TIMEOUT",
        ]
        keys += [f"DB_{role}_{field}" for role in roles for field in ("USER", "PASSWORD")]
        with (root / f"{service}.env").open("x") as out:
            for key in keys:
                print(f"{key}={settings[key]}", file=out)
    for folder in ("private-store", "spool", "worker-scratch", "prep"):
        (root / folder).mkdir()


def serve(root: Path) -> None:
    import uvicorn

    from session.lab_support import provision, same_origin
    from taqamind.backend.postgres_app import create_postgres_app

    os.environ["TAQAMIND_BACKEND_REQUEST_KEY"] = secrets.token_hex(32)
    app = create_postgres_app()

    def db(role):
        return Database(DatabaseConfig.from_env(role=role, env_file=str(root / "api.env")))

    with db(DatabaseRole.APPLICATION) as api, db(DatabaseRole.AUTH) as auth:
        org, fac, _, email, pwd, reviewer, review_pwd = provision(
            app,
            ORIGIN,
            api,
            auth,
            analysis_permissions=(
                "analytics:create",
                "optimization:execute",
                "integration:execute",
            ),
        )
    with (root / "actors.json").open("x") as out:
        json.dump(
            dict(
                org=str(org),
                factory=str(fac.factory_id),
                analyst=[email, pwd],
                reviewer=[reviewer, review_pwd],
            ),
            out,
        )
    uvicorn.run(
        same_origin(app, Path("frontend/dist")),
        host="127.0.0.1",
        port=4199,
        ssl_certfile=str(root / "server.crt"),
        ssl_keyfile=str(root / "server.key"),
        access_log=False,
        proxy_headers=False,
    )


def main():
    if not __debug__ or os.getenv("GITHUB_ACTIONS") != "true" or sys.platform != "linux":
        raise RuntimeError("Disposable Linux Actions runner required")
    os.umask(0o077)
    root = Path(os.environ["RUNNER_TEMP"]) / "bakery-ci"
    service = sys.argv[1]
    if service == "prepare":
        prepare(root)
        return
    if service in ("api", "scanner", "scan-check"):
        os.environ["TAQAMIND_BACKEND_LOCAL_CLAMD_SOCKET"] = str(root / "av/clamd.sock")
    if service not in ("api", "worker", "scanner", "scan-check"):
        raise SystemExit(2)
    os.environ.update(
        TAQAMIND_BACKEND_BROWSER_ORIGIN=ORIGIN,
        TAQAMIND_BACKEND_DATABASE_ENV_FILE=str(root / f"{service}.env"),
        TAQAMIND_BACKEND_ENVIRONMENT="local_database_verification",
        TAQAMIND_UPLOAD_PROFILE="bakery_science",
        TAQAMIND_BACKEND_ENABLE_SCOPED_SCIENCE="1",
        TAQAMIND_BACKEND_LOCAL_SCANNER_SPOOL=str(root / "spool"),
        TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH=str(root / "prep"),
        TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT=str(root / "private-store"),
        TAQAMIND_BACKEND_LOCAL_WORKER_SCRATCH=str(root / "worker-scratch"),
    )
    if service == "scan-check":
        from taqamind.backend.customer_intake import CustomerIntake
        from taqamind.backend.services import BackendError

        CustomerIntake.check_bytes(b"batch,kg\nA,42\n")
        # Harmless industry standard antivirus test string, never an application input.
        try:
            CustomerIntake.check_bytes(
                b"X5O!P%@AP[4" + bytes([92]) + b"PZX54(P^)7CC)7}$EICAR-STANDARD-"
                b"ANTIVIRUS-TEST-FILE!$H+H*"
            )
        except BackendError as error:
            if error.status != 422:
                raise
        else:
            raise RuntimeError("Antivirus self-test failed")
        print("CLAMD_CLEAN_AND_REJECTION_VERIFIED")
    elif service == "api":
        serve(root)
    else:
        from taqamind.backend.scientific_runtime import main as run_service

        run_service()


if __name__ == "__main__":
    main()
