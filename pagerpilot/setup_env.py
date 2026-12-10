"""Generate unique local credentials. Only model settings are copied from --source."""
import argparse
import os
from pathlib import Path
import secrets

SECRET_NAMES = ("A2A_PEER_TOKEN", "APPROVAL_HMAC_SECRET", "POLLER_TOKEN", "TRIAGE_API_TOKEN",
                "MEMORY_HMAC_KEY", "PG_SUPERUSER_PW", "PG_OBSERVER_PW", "PG_REMEDIATOR_PW",
                "REDIS_OBSERVER_PW", "REDIS_REMEDIATOR_PW", "REDIS_SHOP_PW", "OPSDB_ADMIN_PW",
                "OPSDB_TRIAGE_PW", "OPSDB_REMEDIATOR_PW", "PG_SHOP_PW")


def read_values(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def generate(output, source=None):
    template = Path(__file__).resolve().parents[1] / ".env.example"
    values = read_values(template)
    if source:
        old = read_values(source)
        for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "EMBED_MODEL"):
            if name in old:
                values[name] = old[name]
    values.update({name:secrets.token_hex(32) for name in SECRET_NAMES})
    values["APPROVER_USERS"] = "alekya:" + secrets.token_urlsafe(24)
    values["EVAL_APPROVER"] = values["APPROVER_USERS"]
    output = Path(output)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        f.write("# Generated locally. Do not commit or share.\n")
        for key, value in values.items():
            if "\n" in value or "\r" in value:
                raise ValueError("multiline environment values are not supported")
            f.write(f"{key}={value}\n")
    os.chmod(output, 0o600)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="existing .env; copy model settings only")
    parser.add_argument("--output", default=".env", help="new file; existing files are never overwritten")
    args = parser.parse_args()
    path = generate(args.output, args.source)
    print(f"Created {path}. Approval credentials are in APPROVER_USERS. No secrets printed.")


if __name__ == "__main__":
    main()
