"""Apply pending numbered SQL migrations in one transaction per file."""

from pathlib import Path

from sqlalchemy import text

from studio.database import engine

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def migrate() -> list[str]:
    applied: list[str] = []
    with engine.begin() as connection:
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(741982104)")
        connection.exec_driver_sql(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                   migration_id TEXT PRIMARY KEY,
                   applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
               )"""
        )
    for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        with engine.begin() as connection:
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(741982104)")
            known = connection.execute(
                text("SELECT 1 FROM schema_migrations WHERE migration_id = :migration_id"),
                {"migration_id": path.name},
            ).first()
            if known is not None:
                continue
            connection.exec_driver_sql(path.read_text(encoding="utf-8"))
            connection.execute(
                text("INSERT INTO schema_migrations (migration_id) VALUES (:migration_id)"),
                {"migration_id": path.name},
            )
            applied.append(path.name)
    return applied


if __name__ == "__main__":
    changes = migrate()
    print("Applied: " + (", ".join(changes) if changes else "none"))

