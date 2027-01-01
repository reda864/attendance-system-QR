from django.db import IntegrityError
from django.test import TestCase
from rest_framework.test import APIClient

from users.models import Classe, Semester, SemesterEnrollment, Student, User


class SemesterEnrollmentTests(TestCase):
    def setUp(self):
        self.classe = Classe.objects.create(name="SMI", code="SMI")
        self.s1 = Semester.objects.create(classe=self.classe, code="S1")
        self.s3 = Semester.objects.create(classe=self.classe, code="S3")
        self.student = Student.objects.create(
            first_name="Youssef",
            last_name="El Amrani",
            code_massar="R130123456",
            classe=self.classe,
        )

    def test_student_can_be_enrolled_in_multiple_semesters_in_same_year(self):
        SemesterEnrollment.objects.create(
            student=self.student,
            semester=self.s1,
            academic_year="2025-2026",
            enrollment_type="retake",
        )
        SemesterEnrollment.objects.create(
            student=self.student,
            semester=self.s3,
            academic_year="2025-2026",
            enrollment_type="regular",
        )

        self.assertEqual(self.student.semester_enrollments.count(), 2)

    def test_duplicate_semester_registration_in_same_year_is_rejected(self):
        SemesterEnrollment.objects.create(
            student=self.student,
            semester=self.s1,
            academic_year="2025-2026",
        )

    def test_student_semester_endpoint_updates_existing_registration(self):
        admin = User.objects.create_user(
            email="admin@example.com",
            password="password123",
            first_name="Admin",
            last_name="User",
            role="admin",
        )
        client = APIClient()
        client.force_authenticate(user=admin)
        url = f"/api/v1/students/{self.student.pk}/semesters/"

        created = client.post(
            url,
            {
                "semester": self.s1.pk,
                "academic_year": "2025-2026",
                "enrollment_type": "regular",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201)

        updated = client.post(
            url,
            {
                "semester": self.s1.pk,
                "academic_year": "2025-2026",
                "enrollment_type": "retake",
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["enrollment_type"], "retake")
        self.assertEqual(client.get(url).data[0]["enrollment_type"], "retake")
        self.assertEqual(self.student.semester_enrollments.count(), 1)

        with self.assertRaises(IntegrityError):
            SemesterEnrollment.objects.create(
                student=self.student,
                semester=self.s1,
                academic_year="2025-2026",
            )


# Create your tests here.
