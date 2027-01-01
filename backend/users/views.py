import logging
from typing import Type, cast

from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.http import FileResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenRefreshView

from .models import (
    Classe,
    Module,
    ModuleEnrollment,
    Semester,
    SemesterEnrollment,
    Student,
    User,
)
from .permissions import IsAdmin, IsAdminOrTeacher
from .roles import acting_as_teacher, get_active_role
from .serializers import (
    BulkEnrollmentSerializer,
    ClasseSerializer,
    LoginSerializer,
    ModuleEnrollmentSerializer,
    ModuleSerializer,
    SemesterEnrollmentSerializer,
    SemesterSerializer,
    StudentSerializer,
    SwitchRoleSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)
from .student_import import build_import_template, import_students_from_excel
from .throttles import LoginRateThrottle, TokenRefreshRateThrottle
from .tokens import AppRefreshToken

logger = logging.getLogger(__name__)


def _auth_response(user: User, active_role: str | None = None) -> dict:
    refresh = AppRefreshToken.for_user(user, active_role=active_role)
    user.active_role = refresh["active_role"]
    return {
        "refresh": str(refresh),
        "access": str(refresh.access_token),
        "user": UserSerializer(user).data,
    }


class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user: User = serializer.validated_data["user"]
        logger.info(f"User {user.email} logged in successfully.")
        return Response(_auth_response(user))


class SwitchRoleView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = SwitchRoleSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        user = cast(User, request.user)
        new_role = serializer.validated_data["role"]
        logger.info(f"User {user.email} switched active role to {new_role}.")
        return Response(_auth_response(user, active_role=new_role))


class TokenRefreshView(TokenRefreshView):
    """Preserves custom JWT claims (active_role) when refreshing tokens."""

    throttle_classes = [TokenRefreshRateThrottle]

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if response.status_code != 200:
            return response

        refresh_token = request.data.get("refresh")
        if not refresh_token:
            return response

        try:
            token = AppRefreshToken(refresh_token)
            active_role = token.payload.get("active_role")
        except Exception:
            return response

        if not active_role:
            return response

        access = AppRefreshToken(refresh_token).access_token
        data = response.data
        if isinstance(data, dict) and "access" in data:
            data["access"] = str(access)
            if "refresh" in data:
                new_refresh = AppRefreshToken(data["refresh"])
                new_refresh["active_role"] = active_role
                data["refresh"] = str(new_refresh)
            response.data = data
        return response


class UserViewSet(viewsets.ModelViewSet):
    queryset = (
        User.objects.select_related("student_profile__classe")
        .prefetch_related("assigned_classes", "teaching_modules")
        .order_by("-created_at")
    )
    permission_classes = [IsAuthenticated, IsAdmin]
    lookup_value_regex = r"\d+"

    def get_serializer_class(self) -> Type[BaseSerializer]:
        if self.action == "create":
            return UserCreateSerializer
        if self.action in ("update", "partial_update"):
            return UserUpdateSerializer
        return UserSerializer

    @action(detail=True, methods=["post"], url_path="toggle-active")
    def toggle_active(self, request, pk=None):
        user = self.get_object()
        if user == request.user:
            return Response(
                {"error": "Vous ne pouvez pas désactiver votre propre compte."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user.is_active = not user.is_active
        user.save(update_fields=["is_active"])
        return Response(UserSerializer(user).data)

    def destroy(self, request, *args, **kwargs):
        user = self.get_object()
        if user == request.user:
            return Response(
                {"error": "Vous ne pouvez pas supprimer votre propre compte."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {
                    "error": (
                        "Impossible de supprimer cet utilisateur car il est "
                        "assigné comme enseignant à un ou plusieurs modules, ou "
                        "référencé par d'autres données. Désactivez-le à la place, "
                        "ou réassignez d'abord ses modules."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class ClasseViewSet(viewsets.ModelViewSet):
    queryset = Classe.objects.all().order_by("name", "academic_year")
    serializer_class = ClasseSerializer
    permission_classes = [IsAuthenticated, IsAdmin]
    lookup_value_regex = r"\d+"

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated(), IsAdminOrTeacher()]
        return super().get_permissions()

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if acting_as_teacher(user):
            return qs.filter(
                Q(semesters__modules__teacher=user) | Q(sessions__teacher=user)
            ).distinct()
        return qs

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {
                    "error": (
                        "Impossible de supprimer cette classe car elle contient "
                        "encore des étudiants ou des données associées."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class SemesterViewSet(viewsets.ModelViewSet):
    queryset = Semester.objects.select_related("classe").order_by(
        "classe__name", "order", "code"
    )
    serializer_class = SemesterSerializer
    permission_classes = [IsAuthenticated, IsAdmin]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated(), IsAdminOrTeacher()]
        return super().get_permissions()

    def get_queryset(self):
        qs = super().get_queryset()
        classe_id = self.request.query_params.get("classe")
        if classe_id:
            qs = qs.filter(classe_id=classe_id)
        user = self.request.user
        if acting_as_teacher(user):
            qs = qs.filter(modules__teacher=user).distinct()
        return qs


class ModuleViewSet(viewsets.ModelViewSet):
    queryset = Module.objects.select_related(
        "semester__classe", "teacher"
    ).order_by("semester__classe__name", "semester__order", "name")
    serializer_class = ModuleSerializer
    permission_classes = [IsAuthenticated, IsAdmin]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated(), IsAdminOrTeacher()]
        return super().get_permissions()

    def get_queryset(self):
        qs = super().get_queryset()
        semester_id = self.request.query_params.get("semester")
        classe_id = self.request.query_params.get("classe")
        if semester_id:
            qs = qs.filter(semester_id=semester_id)
        if classe_id:
            qs = qs.filter(semester__classe_id=classe_id)
        user = self.request.user
        if acting_as_teacher(user):
            qs = qs.filter(teacher=user)
        return qs

    @action(detail=True, methods=["get"], url_path="students")
    def students(self, request, pk=None):
        module = self.get_object()
        enrollments = (
            ModuleEnrollment.objects.filter(module=module, is_active=True)
            .select_related("student__classe")
            .order_by("student__last_name", "student__first_name")
        )
        data = [
            {
                "enrollment_id": enr.id,
                "student_id": enr.student_id,
                "first_name": enr.student.first_name,
                "last_name": enr.student.last_name,
                "code_massar": enr.student.code_massar,
                "classe_id": enr.student.classe_id,
                "classe_name": enr.student.classe.name,
                "enrollment_type": enr.enrollment_type,
                "enrollment_type_display": enr.get_enrollment_type_display(),
                "group": enr.group,
                "academic_year": enr.academic_year,
            }
            for enr in enrollments
        ]
        return Response(data)


class StudentViewSet(viewsets.ModelViewSet):
    queryset = Student.objects.select_related("classe", "user").order_by("last_name")
    serializer_class = StudentSerializer
    permission_classes = [IsAuthenticated, IsAdminOrTeacher]

    def get_queryset(self):
        qs = super().get_queryset()
        classe_id = self.request.query_params.get("classe")
        if classe_id:
            qs = qs.filter(classe_id=classe_id)
        return qs

    def get_permissions(self):
        if self.action == "semesters" and self.request.method == "POST":
            return [IsAuthenticated(), IsAdmin()]
        if self.action in (
            "create",
            "update",
            "partial_update",
            "destroy",
            "import_excel",
            "import_template",
        ):
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated(), IsAdminOrTeacher()]

    @action(
        detail=False,
        methods=["post"],
        url_path="import-excel",
        parser_classes=[MultiPartParser, FormParser],
    )
    def import_excel(self, request):
        upload = request.FILES.get("file")
        if not upload:
            return Response(
                {"error": "Aucun fichier reçu. Envoyez un fichier Excel (.xlsx)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        name = upload.name.lower()
        if not (name.endswith(".xlsx") or name.endswith(".xls")):
            return Response(
                {"error": "Format non supporté. Utilisez un fichier .xlsx."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = import_students_from_excel(upload)
        logger.info(
            "Student import by %s: created=%s updated=%s errors=%s",
            request.user.email,
            result["created"],
            result["updated"],
            len(result["errors"]),
        )
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="import-template")
    def import_template(self, request):
        buffer = build_import_template()
        return FileResponse(
            buffer,
            as_attachment=True,
            filename="modele_import_etudiants.xlsx",
            content_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
        )

    @action(detail=True, methods=["get", "post"], url_path="modules")
    def modules(self, request, pk=None):
        student = self.get_object()
        if request.method == "GET":
            enrollments = student.module_enrollments.filter(
                is_active=True
            ).select_related("module__semester__classe")
            serializer = ModuleEnrollmentSerializer(enrollments, many=True)
            return Response(serializer.data)

        # POST: Inscription à un module (normal, enjambement, etc.)
        module_id = request.data.get("module_id") or request.data.get("module")
        if not module_id:
            return Response(
                {"error": "module_id requis."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            module = Module.objects.get(pk=module_id)
        except Module.DoesNotExist:
            return Response(
                {"error": "Module introuvable."}, status=status.HTTP_404_NOT_FOUND
            )

        academic_year = request.data.get("academic_year", "2025-2026")
        enrollment_type = request.data.get("enrollment_type", "regular")
        group = request.data.get("group", "")

        enrollment, created = ModuleEnrollment.objects.update_or_create(
            student=student,
            module=module,
            academic_year=academic_year,
            defaults={
                "enrollment_type": enrollment_type,
                "group": group,
                "is_active": True,
            },
        )
        return Response(
            ModuleEnrollmentSerializer(enrollment).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get", "post"], url_path="semesters")
    def semesters(self, request, pk=None):
        student = self.get_object()
        if request.method == "GET":
            enrollments = student.semester_enrollments.filter(
                is_active=True
            ).select_related("semester__classe")
            return Response(SemesterEnrollmentSerializer(enrollments, many=True).data)

        payload = {**request.data, "student": student.pk}
        semester_id = request.data.get("semester")
        academic_year = request.data.get("academic_year", "2025-2026")
        existing = None
        if str(semester_id).isdigit() and isinstance(academic_year, str):
            existing = SemesterEnrollment.objects.filter(
                student=student,
                semester_id=semester_id,
                academic_year=academic_year,
            ).first()

        serializer = SemesterEnrollmentSerializer(instance=existing, data=payload)
        serializer.is_valid(raise_exception=True)
        enrollment = serializer.save(is_active=True)
        return Response(
            SemesterEnrollmentSerializer(enrollment).data,
            status=status.HTTP_200_OK if existing else status.HTTP_201_CREATED,
        )


class SemesterEnrollmentViewSet(viewsets.ModelViewSet):
    queryset = SemesterEnrollment.objects.select_related(
        "student__classe", "semester__classe"
    ).order_by("-created_at")
    serializer_class = SemesterEnrollmentSerializer
    permission_classes = [IsAuthenticated, IsAdminOrTeacher]

    def get_queryset(self):
        qs = super().get_queryset()
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(student_id=student_id)
        semester_id = self.request.query_params.get("semester")
        if semester_id:
            qs = qs.filter(semester_id=semester_id)
        classe_id = self.request.query_params.get("classe")
        if classe_id:
            qs = qs.filter(semester__classe_id=classe_id)
        academic_year = self.request.query_params.get("academic_year")
        if academic_year:
            qs = qs.filter(academic_year=academic_year)
        return qs

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated(), IsAdminOrTeacher()]


class ModuleEnrollmentViewSet(viewsets.ModelViewSet):
    """
    Gestion des inscriptions pédagogiques aux modules.
    Permet de gérer l'enjambement (ex. étudiant de S3 inscrit à un module de S1).
    """

    queryset = ModuleEnrollment.objects.select_related(
        "student__classe", "module__semester__classe"
    ).order_by("-created_at")
    serializer_class = ModuleEnrollmentSerializer
    permission_classes = [IsAuthenticated, IsAdminOrTeacher]

    def get_queryset(self):
        qs = super().get_queryset()
        student_id = self.request.query_params.get("student")
        if student_id:
            qs = qs.filter(student_id=student_id)
        module_id = self.request.query_params.get("module")
        if module_id:
            qs = qs.filter(module_id=module_id)
        classe_id = self.request.query_params.get("classe")
        if classe_id:
            qs = qs.filter(student__classe_id=classe_id)
        enrollment_type = self.request.query_params.get("type")
        if enrollment_type:
            qs = qs.filter(enrollment_type=enrollment_type)
        academic_year = self.request.query_params.get("academic_year")
        if academic_year:
            qs = qs.filter(academic_year=academic_year)

        user = self.request.user
        if acting_as_teacher(user):
            # Enseignant voit les inscriptions à ses modules
            qs = qs.filter(module__teacher=user)

        return qs

    def get_permissions(self):
        if self.action in (
            "create",
            "update",
            "partial_update",
            "destroy",
            "bulk_enroll",
        ):
            return [IsAuthenticated(), IsAdmin()]
        return [IsAuthenticated(), IsAdminOrTeacher()]

    @action(detail=False, methods=["post"], url_path="bulk-enroll")
    def bulk_enroll(self, request):
        serializer = BulkEnrollmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        student_ids = data.get("student_ids") or []
        classe_id = data.get("classe_id")
        module_ids = data["module_ids"]
        academic_year = data.get("academic_year", "2025-2026")
        enrollment_type = data.get("enrollment_type", "regular")
        group = data.get("group", "")

        if classe_id:
            class_students = list(
                Student.objects.filter(classe_id=classe_id).values_list("pk", flat=True)
            )
            student_ids = list(set(student_ids + class_students))

        if not student_ids:
            return Response(
                {"error": "Aucun étudiant spécifié ou trouvé dans la classe."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_count = 0
        for s_id in student_ids:
            for m_id in module_ids:
                _, created = ModuleEnrollment.objects.get_or_create(
                    student_id=s_id,
                    module_id=m_id,
                    academic_year=academic_year,
                    defaults={
                        "enrollment_type": enrollment_type,
                        "group": group,
                        "is_active": True,
                    },
                )
                if created:
                    created_count += 1

        return Response(
            {
                "message": f"{created_count} inscription(s) créée(s) avec succès.",
                "created_count": created_count,
                "total_targeted": len(student_ids) * len(module_ids),
            },
            status=status.HTTP_201_CREATED,
        )


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = cast(User, request.user)
        user = User.objects.select_related(
            "student_profile__classe"
        ).get(pk=user.pk)
        user.active_role = get_active_role(request.user)
        return Response(UserSerializer(user).data)
