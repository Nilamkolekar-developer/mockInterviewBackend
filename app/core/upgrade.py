"""Adds new columns to a database made by an older version. Old data stays."""
from sqlalchemy import Engine, inspect, text

NEW_COLUMNS = [
    ("users", "role", "VARCHAR(20) NOT NULL DEFAULT 'candidate'"),
    ("users", "phone", "VARCHAR(20) NOT NULL DEFAULT ''"),
    ("users", "token_version", "INTEGER NOT NULL DEFAULT 0"),
    ("email_jobs", "is_secret", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("interviewer_profiles", "upi_id", "VARCHAR(100) NOT NULL DEFAULT ''"),
    ("payments", "method", "VARCHAR(20) NOT NULL DEFAULT ''"),
    ("payments", "gateway_id", "VARCHAR(60) NOT NULL DEFAULT ''"),
    ("payments", "pay_url", "VARCHAR(300) NOT NULL DEFAULT ''"),
    ("payments", "transaction_id", "VARCHAR(60) NOT NULL DEFAULT ''"),
    ("payments", "bank_ref", "VARCHAR(60) NOT NULL DEFAULT ''"),
    ("payments", "paid_with", "VARCHAR(80) NOT NULL DEFAULT ''"),
    ("payments", "fee", "INTEGER NOT NULL DEFAULT 0"),
    ("earnings", "paid_at", "TIMESTAMP WITH TIME ZONE"),
    ("users", "wrong_logins", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "locked_until", "TIMESTAMP WITH TIME ZONE"),
    ("bookings", "candidate_joined_at", "TIMESTAMP WITH TIME ZONE"),
    ("bookings", "interviewer_joined_at", "TIMESTAMP WITH TIME ZONE"),
    ("bookings", "absent", "VARCHAR(20) NOT NULL DEFAULT ''"),
    ("bookings", "absent_note", "VARCHAR(400) NOT NULL DEFAULT ''"),
    ("bookings", "cancel_note", "VARCHAR(400) NOT NULL DEFAULT ''"),
]


def upgrade_database(engine: Engine) -> None:
    for table, column, kind in NEW_COLUMNS:
        if column in {c["name"] for c in inspect(engine).get_columns(table)}:
            continue
        with engine.begin() as db:
            db.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {kind}"))
            if column == "role":
                db.execute(text("UPDATE users SET role = 'interviewer' WHERE id IN (SELECT user_id FROM interviewer_profiles)"))