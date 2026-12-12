"""PostgreSQL: refuse overlapping pending/confirmed lessons for the same instructor.

Skipped on SQLite (local development). See bookings/db.py.
"""

from django.db import migrations

from bookings.db import add_overlap_constraint, drop_overlap_constraint


class Migration(migrations.Migration):
    dependencies = [("bookings", "0001_initial")]

    operations = [migrations.RunPython(add_overlap_constraint, drop_overlap_constraint)]
