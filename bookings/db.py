"""PostgreSQL-only safety net: the database itself refuses overlapping lessons for one instructor.

Added by a migration that does nothing on SQLite (local development), where the
application-level check under a row lock is the only guard.
"""

OVERLAP_CONSTRAINT = "booking_no_overlap"

ADD_OVERLAP_CONSTRAINT = f"""
ALTER TABLE bookings_booking
  ADD CONSTRAINT {OVERLAP_CONSTRAINT}
  EXCLUDE USING gist (
    instructor_id WITH =,
    tstzrange(start_at, end_at, '[)') WITH &&
  )
  WHERE (status IN ('pending', 'confirmed'));
"""

DROP_OVERLAP_CONSTRAINT = f"ALTER TABLE bookings_booking DROP CONSTRAINT IF EXISTS {OVERLAP_CONSTRAINT};"


def add_overlap_constraint(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
        schema_editor.execute(ADD_OVERLAP_CONSTRAINT)


def drop_overlap_constraint(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(DROP_OVERLAP_CONSTRAINT)
