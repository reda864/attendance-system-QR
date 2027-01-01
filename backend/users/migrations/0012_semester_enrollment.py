import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0011_moduleenrollment"),
    ]

    operations = [
        migrations.CreateModel(
            name="SemesterEnrollment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "academic_year",
                    models.CharField(
                        blank=True,
                        default="2025-2026",
                        max_length=20,
                        verbose_name="Année universitaire",
                    ),
                ),
                (
                    "enrollment_type",
                    models.CharField(
                        choices=[
                            ("regular", "Normal (Semestre courant)"),
                            ("retake", "Enjambement / Dette (Rattrapage)"),
                            ("repeater", "Ajourné / Redoublant"),
                        ],
                        default="regular",
                        max_length=20,
                        verbose_name="Type d'inscription",
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="Actif")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "semester",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="student_enrollments",
                        to="users.semester",
                        verbose_name="Semestre",
                    ),
                ),
                (
                    "student",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="semester_enrollments",
                        to="users.student",
                        verbose_name="Étudiant",
                    ),
                ),
            ],
            options={
                "verbose_name": "Inscription Semestre",
                "verbose_name_plural": "Inscriptions Semestres",
                "db_table": "semester_enrollments",
                "ordering": ["-created_at"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("student", "semester", "academic_year"),
                        name="uniq_student_semester_per_academic_year",
                    )
                ],
            },
        ),
    ]
