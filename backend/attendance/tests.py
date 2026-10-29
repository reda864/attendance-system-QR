import datetime
from django.test import TestCase
from django.utils import timezone

from attendance.models import Attendance, SuspiciousAttempt
from attendance.services import AttendanceService
from courses.models import Session
from users.models import Classe, Module, ModuleEnrollment, Semester, Student, User


class MoroccanFacultyEnjambementTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            email="prof@faculte.ma",
            password="password123",
            first_name="Prof",
            last_name="Alami",
            role="teacher",
        )
        # Class S1 (1ère année)
        self.classe_s1 = Classe.objects.create(
            name="SMI 1ère Année", code="SMI-A1", academic_year="2025-2026"
        )
        self.sem_s1 = Semester.objects.create(
            classe=self.classe_s1, code="S1", name="Semestre 1", order=1
        )
        self.mod_algo1 = Module.objects.create(
            semester=self.sem_s1,
            name="Algorithmique 1",
            code="M102",
            teacher=self.teacher,
        )

        # Class S3 (2ème année)
        self.classe_s3 = Classe.objects.create(
            name="SMI 2ème Année", code="SMI-A2", academic_year="2025-2026"
        )
        self.sem_s3 = Semester.objects.create(
            classe=self.classe_s3, code="S3", name="Semestre 3", order=3
        )
        self.mod_web = Module.objects.create(
            semester=self.sem_s3,
            name="Programmation Web",
            code="M304",
            teacher=self.teacher,
        )

        # Student in S3 who has unvalidated S1 module (enjambement / dette)
        self.student_s3 = Student.objects.create(
            first_name="Youssef",
            last_name="El Amrani",
            code_massar="R130123456",
            classe=self.classe_s3,
        )
        # Student in S3 without enjambement
        self.other_student_s3 = Student.objects.create(
            first_name="Fatima",
            last_name="Zahra",
            code_massar="R130987654",
            classe=self.classe_s3,
        )

        # Register Youssef in M102 (Algorithmique 1) as retake (enjambement)
        ModuleEnrollment.objects.create(
            student=self.student_s3,
            module=self.mod_algo1,
            academic_year="2025-2026",
            enrollment_type="retake",
        )

        # Session for Algorithmique 1 (S1)
        self.session_algo = Session.objects.create(
            subject="Algorithmique 1",
            teacher=self.teacher,
            classe=self.classe_s1,
            module=self.mod_algo1,
            date=timezone.localdate(),
            start_time=datetime.time(0, 0),
            end_time=datetime.time(23, 59),
        )
        self.session_algo.generate_qr_token(expiry_minutes=60)

    def test_enjambement_student_can_validate_attendance(self):
        att, sess = AttendanceService.validate_attendance(
            qr_token=self.session_algo.qr_token,
            first_name="Youssef",
            last_name="El Amrani",
            code_massar="R130123456",
            device_id="device-123",
        )
        self.assertIsNotNone(att)
        self.assertEqual(att.student, self.student_s3)
        self.assertEqual(att.session, self.session_algo)

    def test_student_without_enrollment_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            AttendanceService.validate_attendance(
                qr_token=self.session_algo.qr_token,
                first_name="Fatima",
                last_name="Zahra",
                code_massar="R130987654",
                device_id="device-456",
            )
        self.assertIn("pas inscrit", str(ctx.exception))
