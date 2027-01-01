from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.db import models

ROLE_CHOICES = [
    ("admin", "Admin"),
    ("teacher", "Enseignant"),
    ("student", "Étudiant"),
]


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", "admin")
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="teacher")
    is_also_teacher = models.BooleanField(
        default=False,
        help_text="Si coché, un administrateur peut aussi agir comme enseignant.",
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    grade = models.CharField(max_length=100, blank=True, default="")
    phone = models.CharField(max_length=30, blank=True, default="")
    speciality = models.CharField(max_length=100, blank=True, default="")
    assigned_classes = models.ManyToManyField(
        "Classe",
        blank=True,
        related_name="teachers",
        help_text="Classes assignées (enseignants uniquement).",
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    objects = UserManager()

    class Meta:
        db_table = "users"

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.role})"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def is_teacher_capable(self) -> bool:
        return self.role == "teacher" or (
            self.role == "admin" and self.is_also_teacher
        )

    @property
    def available_roles(self) -> list[str]:
        if self.role == "admin" and self.is_also_teacher:
            return ["admin", "teacher"]
        return [self.role]

    def get_assigned_class_ids(self) -> list[int]:
        """Legacy M2M — prefer get_teaching_class_ids() via modules."""
        return list(
            self.assigned_classes.through.objects.filter(user_id=self.pk).values_list(
                "classe_id", flat=True
            )
        )

    def get_teaching_class_ids(self) -> list[int]:
        return list(
            Module.objects.filter(teacher_id=self.pk)
            .values_list("semester__classe_id", flat=True)
            .distinct()
        )

    def get_teaching_module_ids(self) -> list[int]:
        return list(
            Module.objects.filter(teacher_id=self.pk).values_list("pk", flat=True)
        )


class Classe(models.Model):
    """Programme / filière (ex. SDIA) — contient des semestres."""

    name = models.CharField(max_length=100, verbose_name="Nom de la classe")
    code = models.CharField(
        max_length=20,
        blank=True,
        default="",
        verbose_name="Code",
        help_text="Ex. SDIA",
    )
    level = models.CharField(max_length=50, verbose_name="Niveau", blank=True, default="")
    field = models.CharField(max_length=100, verbose_name="Filière", blank=True, default="")
    academic_year = models.CharField(
        max_length=20, verbose_name="Année universitaire", blank=True, default=""
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "classes"
        ordering = ["name", "academic_year"]
        verbose_name = "Classe"
        verbose_name_plural = "Classes"

    def __str__(self):
        label = self.code or self.name
        if self.academic_year:
            return f"{label} ({self.academic_year})"
        return label


class Semester(models.Model):
    """Semestre rattaché à une classe (ex. S5, S6)."""

    classe = models.ForeignKey(
        Classe,
        on_delete=models.CASCADE,
        related_name="semesters",
        verbose_name="Classe",
    )
    code = models.CharField(max_length=20, verbose_name="Code semestre")
    name = models.CharField(max_length=100, blank=True, default="", verbose_name="Libellé")
    order = models.PositiveSmallIntegerField(default=0, verbose_name="Ordre")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "class_semesters"
        ordering = ["order", "code"]
        verbose_name = "Semestre"
        verbose_name_plural = "Semestres"
        constraints = [
            models.UniqueConstraint(
                fields=["classe", "code"], name="uniq_semester_code_per_classe"
            )
        ]

    def __str__(self):
        return f"{self.classe} — {self.code}"


class Module(models.Model):
    """Module rattaché à un semestre, assigné à un enseignant."""

    semester = models.ForeignKey(
        Semester,
        on_delete=models.CASCADE,
        related_name="modules",
        verbose_name="Semestre",
    )
    name = models.CharField(max_length=200, verbose_name="Nom du module")
    code = models.CharField(max_length=50, blank=True, default="", verbose_name="Code")
    teacher = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="teaching_modules",
        verbose_name="Enseignant",
        limit_choices_to=models.Q(role="teacher")
        | models.Q(role="admin", is_also_teacher=True),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "class_modules"
        ordering = ["name"]
        verbose_name = "Module"
        verbose_name_plural = "Modules"

    def __str__(self):
        return f"{self.name} ({self.semester.code})"

    @property
    def classe(self):
        return self.semester.classe


class Student(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="student_profile",
        limit_choices_to={"role": "student"},
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    code_massar = models.CharField(max_length=50, unique=True)
    email = models.CharField(max_length=254, blank=True, default="")
    phone = models.CharField(max_length=30, blank=True, default="")
    classe = models.ForeignKey(
        Classe,
        on_delete=models.PROTECT,
        related_name="students",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "students"

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.code_massar})"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def is_enrolled_in_module(self, module_id: int) -> bool:
        """Return True if student is enrolled in this module (regular or enjambement)."""
        return self.module_enrollments.filter(
            module_id=module_id, is_active=True
        ).exists()

    def get_enrolled_module_ids(self) -> list[int]:
        return list(
            self.module_enrollments.filter(is_active=True).values_list(
                "module_id", flat=True
            )
        )


class ModuleEnrollment(models.Model):
    """
    Inscription pédagogique (IP) d'un étudiant à un module.
    Permet la gestion du système universitaire marocain :
    - Inscription normale (semestre courant)
    - Enjambement / Dette / Rattrapage (module d'un semestre inférieur non validé, ex: S1 pour un étudiant en S3)
    - Redoublement partiel (Ajourné ne reprenant que les modules non validés)
    """

    ENROLLMENT_TYPES = [
        ("regular", "Normal (Semestre courant)"),
        ("retake", "Enjambement / Dette (Rattrapage)"),
        ("repeater", "Ajourné / Redoublant"),
    ]

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="module_enrollments",
        verbose_name="Étudiant",
    )
    module = models.ForeignKey(
        Module,
        on_delete=models.CASCADE,
        related_name="enrollments",
        verbose_name="Module",
    )
    academic_year = models.CharField(
        max_length=20,
        default="2025-2026",
        verbose_name="Année universitaire",
        blank=True,
    )
    enrollment_type = models.CharField(
        max_length=20,
        choices=ENROLLMENT_TYPES,
        default="regular",
        verbose_name="Type d'inscription",
    )
    group = models.CharField(
        max_length=50,
        blank=True,
        default="",
        verbose_name="Groupe / Section",
        help_text="Ex: Section A, Groupe TD 1, TP 2",
    )
    is_active = models.BooleanField(default=True, verbose_name="Actif")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "module_enrollments"
        ordering = ["-created_at"]
        verbose_name = "Inscription Module"
        verbose_name_plural = "Inscriptions Modules"
        constraints = [
            models.UniqueConstraint(
                fields=["student", "module", "academic_year"],
                name="uniq_student_module_per_academic_year",
            )
        ]

    def __str__(self):
        return f"{self.student.full_name} — {self.module.name} ({self.get_enrollment_type_display()})"


class SemesterEnrollment(models.Model):
    """Student's academic registration in a semester, independent of module access."""

    ENROLLMENT_TYPES = [
        ("regular", "Normal (Semestre courant)"),
        ("retake", "Enjambement / Dette (Rattrapage)"),
        ("repeater", "Ajourné / Redoublant"),
    ]

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="semester_enrollments",
        verbose_name="Étudiant",
    )
    semester = models.ForeignKey(
        Semester,
        on_delete=models.CASCADE,
        related_name="student_enrollments",
        verbose_name="Semestre",
    )
    academic_year = models.CharField(
        max_length=20,
        default="2025-2026",
        blank=True,
        verbose_name="Année universitaire",
    )
    enrollment_type = models.CharField(
        max_length=20,
        choices=ENROLLMENT_TYPES,
        default="regular",
        verbose_name="Type d'inscription",
    )
    is_active = models.BooleanField(default=True, verbose_name="Actif")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "semester_enrollments"
        ordering = ["-created_at"]
        verbose_name = "Inscription Semestre"
        verbose_name_plural = "Inscriptions Semestres"
        constraints = [
            models.UniqueConstraint(
                fields=["student", "semester", "academic_year"],
                name="uniq_student_semester_per_academic_year",
            )
        ]

    def __str__(self):
        return (
            f"{self.student.full_name} — {self.semester.code} "
            f"({self.get_enrollment_type_display()})"
        )

