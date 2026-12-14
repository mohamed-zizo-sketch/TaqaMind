import hashlib
import os
import secrets
import ssl
import sys
from pathlib import Path

os.environ["TAQAMIND_UPLOAD_PROFILE"] = "bakery_science"
import uvicorn
from lab_support import provision, same_origin

from taqamind.backend.postgres_app import create_postgres_app
from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole

home = Path(__file__).resolve().parent
os.chdir(home.parent)
dbfile = str(home / "api.env")
if not __debug__:
    raise RuntimeError("Local lab guards require normal Python mode")
command = sys.argv[1]
if command not in (
    "init",
    "setup",
    "worker",
    "scanner",
    "serve",
    "guide",
    "owner-setup",
    "owner-serve",
):
    raise SystemExit("Unknown local lab command")
owner_mode = command in ("owner-setup", "owner-serve")
pins = home / "owner.scopes"
os.environ.pop("TQ_LOCAL_OWNER_SCOPES", None)
if owner_mode and pins.exists():
    os.environ["TQ_LOCAL_OWNER_SCOPES"] = ",".join(pins.read_text().splitlines())
port = 4199 if sys.argv[1] == "guide" else 4198
origin = f"https://127.0.0.1:{port}"
cert = Path("C:/Temp/tq-product-preassembly/private/academic.crt")
assert (
    hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
    == "67496548b1b77760b068accd23cbfae57171b0ee6afe18048dc3564b6f85f80a"
)
for k in tuple(os.environ):
    if k.startswith("TAQAMIND_BACKEND_"):
        del os.environ[k]
key = home / "runtime.key"
if not key.exists() and sys.argv[1] == "init":
    with key.open("x") as f:
        f.write(secrets.token_hex(32))
os.environ.update(
    TAQAMIND_BACKEND_BROWSER_ORIGIN=origin,
    TAQAMIND_BACKEND_DATABASE_ENV_FILE=dbfile,
    TAQAMIND_BACKEND_ENVIRONMENT="local_database_verification",
    TAQAMIND_UPLOAD_PROFILE="bakery_science",
    TAQAMIND_BACKEND_ENABLE_SCOPED_SCIENCE="1",
    TAQAMIND_BACKEND_LOCAL_SCANNER_SPOOL=str(home / "spool"),
    TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH=str(home / "prep"),
    TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT=str(home / "private-store"),
)


def db(role):
    cfg = DatabaseConfig.from_env(role=role, env_file=dbfile)
    assert (cfg.host, cfg.port, cfg.database) == ("127.0.0.1", 55442, "taqamind")
    return Database(cfg)


if sys.argv[1] in ("scanner", "worker"):
    from taqamind.backend.scientific_runtime import main

    os.environ.update(
        TAQAMIND_BACKEND_DATABASE_ENV_FILE=str(home / (sys.argv[1] + ".env")),
        TAQAMIND_BACKEND_LOCAL_WORKER_SCRATCH=str(home / "worker-scratch"),
    )
    main()
    sys.exit()
os.environ["TAQAMIND_BACKEND_REQUEST_KEY"] = key.read_text()
api = db(DatabaseRole.APPLICATION)
with api.read_transaction() as c:
    assert c.exec_driver_sql("SHOW server_version_num").scalar_one() == "170012"
if sys.argv[1] == "init":
    from taqamind.core.persistence import ScientificCatalogReconciler, SigningKeyLifecycleManager

    dbfile = str(home.parent / ".env")
    with db(DatabaseRole.MAINTENANCE) as maintenance, maintenance.transaction() as c:
        SigningKeyLifecycleManager.initialize_key(c)
    with db(DatabaseRole.MIGRATOR) as migrator, migrator.transaction() as c:
        c.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        ScientificCatalogReconciler.sync_to_database(c)
    sys.exit()
app = create_postgres_app()
label = sys.argv[2] if len(sys.argv) > 2 else ("FactoryOwner" if owner_mode else "LOGIN")
if not label.isascii() or not label.replace("-", "").replace("_", "").isalnum():
    raise SystemExit("Invalid local lab account label")
account = home / (label + ".txt")
if command in ("setup", "owner-setup"):
    if owner_mode and label not in ("FactoryOwner", "QA91", "QA92"):
        raise SystemExit("Unknown owner lab")
    assert not account.exists()
    with db(DatabaseRole.AUTH) as auth:
        org, fac, uid, email, pwd, rem, rpw = provision(
            app, origin, api, auth, owner_mode=owner_mode
        )
        if owner_mode:
            with pins.open("a") as pf:
                print(f"{org}/{fac.factory_id}/{uid}", file=pf)
        with account.open("x") as f:
            f.write(
                f"URL: {origin}/login\nMode: Live API\nOrganization ID: {org}\nEmail: {email}\nPassword: {pwd}\nFactory: Bakery Science Lab\nFactory ID: {fac.factory_id}\nRole: {'lab_factory_owner' if owner_mode else 'science_analyst'}\nTask: pre_production_waste_kg (bakery)\nLocal testing only. No sensitive files.\n"
            )
        if not owner_mode:
            with account.with_name(account.stem + "-reviewer.txt").open("x") as f:
                f.write(
                    f"URL: {origin}/login\nMode: Live API\nOrganization ID: {org}\nEmail: {rem}\nPassword: {rpw}\nFactory ID: {fac.factory_id}\nRole: model_reviewer\nIndependent review only.\n"
                )
        import csv

        dest = home / account.stem
        dest.mkdir()
        for name in ["synthetic-bakery-training.csv", "synthetic-bakery-known-records.csv"]:
            rows = list(
                csv.reader(
                    (cert.parent / "bakery" / name).read_text(encoding="utf-8-sig").splitlines()
                )
            )
            assert rows[0][0] == "factory_id"
            for row in rows[1:]:
                row[0] = str(fac.factory_id)
            with (dest / name).open("x", encoding="utf-8", newline="") as out:
                csv.writer(out).writerows(rows)
        print("Provisioned", 204)
    sys.exit()
api.dispose()
assert account.exists()
dist = Path("frontend/dist")
if command in ("guide", "owner-serve"):
    from local_copilot import install

    install(app, home / "guide.enabled")
serve = same_origin(app, dist)
uvicorn.run(
    serve,
    host="127.0.0.1",
    port=port,
    ssl_certfile=str(cert),
    ssl_keyfile=str(cert.with_suffix(".key")),
    access_log=False,
    log_level="warning",
    proxy_headers=False,
)
