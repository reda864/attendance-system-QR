from django.db import migrations


def fix_legacy_session_columns(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'sessions' AND column_name = 'niveau';
            """
        )
        if cursor.fetchone():
            cursor.execute(
                """
                UPDATE sessions SET niveau = '' WHERE niveau IS NULL;
                ALTER TABLE sessions ALTER COLUMN niveau SET DEFAULT '';
                ALTER TABLE sessions ALTER COLUMN niveau DROP NOT NULL;
                """
            )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0011_fix_session_module_fk"),
    ]

    operations = [
        migrations.RunPython(fix_legacy_session_columns, noop_reverse),
    ]
