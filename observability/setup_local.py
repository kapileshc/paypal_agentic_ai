"""Create the private local Langfuse settings once, preserving existing credentials."""
from pathlib import Path
from secrets import token_hex
from uuid import uuid4


def main():
    folder = Path(".local/langfuse")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "langfuse.env"
    if path.exists():
        print("Using existing local settings.")
        return
    db, storage = token_hex(24), token_hex(24)
    values = {
        "DATABASE_URL": f"postgresql://postgres:{db}@postgres:5432/postgres", "POSTGRES_PASSWORD": db,
        "SALT": token_hex(32), "NEXTAUTH_SECRET": token_hex(32), "ENCRYPTION_KEY": token_hex(32),
        "CLICKHOUSE_PASSWORD": token_hex(24), "REDIS_AUTH": token_hex(24), "MINIO_ROOT_PASSWORD": storage,
        "LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY": storage, "LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY": storage,
        "LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY": storage, "TELEMETRY_ENABLED": "false",
        "LANGFUSE_INIT_ORG_ID": "relay-local", "LANGFUSE_INIT_ORG_NAME": "Relay",
        "LANGFUSE_INIT_PROJECT_ID": "relay-agent", "LANGFUSE_INIT_PROJECT_NAME": "PayPal Agent",
        "LANGFUSE_INIT_PROJECT_PUBLIC_KEY": "pk-lf-"+str(uuid4()), "LANGFUSE_INIT_PROJECT_SECRET_KEY": "sk-lf-"+str(uuid4()),
        "LANGFUSE_INIT_USER_EMAIL": "interviewer@relay.local", "LANGFUSE_INIT_USER_NAME": "Relay",
        "LANGFUSE_INIT_USER_PASSWORD": token_hex(20),
    }
    with path.open("x", encoding="utf8") as out:
        out.writelines(f"{key}={value}\n" for key,value in values.items())
    print("Created local settings in .local/langfuse/langfuse.env")


if __name__ == "__main__":
    main()
