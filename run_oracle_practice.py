"""Run the fictional three-source exercise with a dedicated Oracle review scope."""
from __future__ import annotations

import argparse
from pathlib import Path
import re

from kkpilot.cloud.applicants import OraclePractice
from kkpilot.cloud.clients import database_factory
from kkpilot.cloud.config import REGION, load_config
from kkpilot.cloud.contracts import CloudError
from kkpilot.cloud.web import validate_reviewer
from kkpilot.config import Config
from kkpilot.server import PilotServer


def database_target(config):
    """Validate only database settings. This process has no queue or model client."""
    db = config.get("database")
    if not isinstance(db, dict) or config.get("region") != REGION:
        raise ValueError("Expected the supported region and database section.")
    required = {"id", "user", "host", "service_name", "private_endpoint_verified",
                "password_env", "wallet_dir_env", "wallet_password_env"}
    if set(db) != required:
        raise ValueError("Use the practice configuration template and environment references.")
    if db["private_endpoint_verified"] is not True or db["user"] != "KK_RUNTIME":
        raise ValueError("Use a verified private database and the runtime account.")
    if not str(db["id"]).startswith("ocid1.autonomousdatabase.oc1." + REGION + "."):
        raise ValueError("The database must be in the configured region.")
    if not re.fullmatch(r"[A-Za-z0-9.-]+\.ap-batam-1\.oraclecloud\.com", str(db["host"])):
        raise ValueError("Check the private database host.")
    for name in ("password_env", "wallet_dir_env", "wallet_password_env"):
        if not re.fullmatch(r"KK_CLOUD_[A-Z0-9_]{1,80}", str(db[name])):
            raise ValueError("Supply environment variable names, never their values.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,256}", str(db["service_name"])):
        raise ValueError("Check the database service name.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(config.get("scope_id", ""))):
        raise ValueError("Supply a stable exercise scope.")
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--port", type=int, default=8877)
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / "runtime" / "oracle-practice")
    parser.add_argument("--execute", action="store_true", help="Connect to the configured database.")
    args = parser.parse_args()
    try:
        config = database_target(load_config(args.config))
        actor = validate_reviewer(args.reviewer)
        local = Config(port=args.port, data_dir=args.data_dir)
    except (CloudError, OSError, ValueError, TypeError):
        parser.error("Check the private configuration, environment variable names and reviewer identity.")
    if not args.execute:
        print("Configuration structure checked. No connection opened and no data written.")
        return
    try:
        import oracledb
    except ImportError:
        parser.error("Install the Oracle operator requirements in a separate virtual environment.")
    store = OraclePractice(database_factory(config, oracledb), oracledb, config, actor)
    server = PilotServer(local, applicant_store=store)
    print(f"Oracle practice scope: {store.scope_id}", flush=True)
    print(f"Three-source Oracle practice: http://127.0.0.1:{server.server_address[1]}/cross", flush=True)
    try:
        server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
