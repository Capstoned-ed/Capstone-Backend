from rest_framework.test import APITestCase
from django.urls import reverse
from rest_framework import status
from django.contrib.auth import get_user_model
from accounts.models import Role
from .models import (
    CredentialType,
    CredentialRequest,
    RequestStatus,
    StudentClearance,
    ClearanceStatus,
)
from audit.models import AuditLog
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile

User = get_user_model()


class CredentialRequestAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='admin1', email='a@test.com', password='p', role=Role.ADMIN
        )
        self.registrar = User.objects.create_user(
            username='reg1', email='r@test.com', password='p', role=Role.REGISTRAR
        )
        self.student1 = User.objects.create_user(
            username='stud1', email='s1@test.com', password='p', role=Role.STUDENT
        )
        self.student2 = User.objects.create_user(
            username='stud2', email='s2@test.com', password='p', role=Role.STUDENT
        )
        self.staff = User.objects.create_user(
            username='staff1', email='st@test.com', password='p', role=Role.STAFF
        )

        self.ctype = CredentialType.objects.create(
            code='TOR', name='Transcript', price=Decimal('150.00'), processing_days=5
        )

        self.req1 = CredentialRequest.objects.create(
            user=self.student1, credential_type=self.ctype
        )
        self.req2 = CredentialRequest.objects.create(
            user=self.student2, credential_type=self.ctype
        )

        StudentClearance.objects.create(
            user=self.student1,
            status=ClearanceStatus.APPROVED,
            file=SimpleUploadedFile("dummy.pdf", b"content",
                                    content_type="application/pdf")
        )

        self.url_list = reverse('credentialrequest-list')
        self.url_detail1 = reverse(
            'credentialrequest-detail', kwargs={'pk': self.req1.pk}
        )
        self.url_detail2 = reverse(
            'credentialrequest-detail', kwargs={'pk': self.req2.pk}
        )

    def test_student_data_isolation_list(self):
        """Student 1 should only see req1, not req2."""
        self.client.force_authenticate(user=self.student1)
        response = self.client.get(self.url_list)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['id'], str(self.req1.id))

    def test_student_direct_object_access_prevention(self):
        """Student 1 trying to access Student 2's request via direct ID returns 404."""
        self.client.force_authenticate(user=self.student1)
        response = self.client.get(self.url_detail2)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_role_based_list_access(self):
        """Registrar and Admin see all requests; Staff sees verified requests."""
        for user in [self.registrar, self.admin]:
            self.client.force_authenticate(user=user)
            response = self.client.get(self.url_list)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(len(response.data), 2)

        self.client.force_authenticate(user=self.staff)
        response = self.client.get(self.url_list)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)

        # Once moved to PROCESSING, Staff sees it
        self.req1.status = 'PROCESSING'
        self.req1.save()
        response = self.client.get(self.url_list)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_student_can_create_request_audited(self):
        self.client.force_authenticate(user=self.student1)
        data = {'credential_type': self.ctype.id}
        response = self.client.post(self.url_list, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['user'], self.student1.id)

        # Verify Audit Log
        log = AuditLog.objects.filter(action='REQUEST_CREATED').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.actor, self.student1)
        self.assertEqual(log.new_state['credential_type'], 'TOR')

    def test_role_based_creation_restrictions(self):
        """Staff, Registrar, and Admin cannot create requests."""
        data = {'credential_type': self.ctype.id}
        for user in [self.staff, self.registrar, self.admin]:
            self.client.force_authenticate(user=user)
            response = self.client.post(self.url_list, data, format='json')
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_student_cannot_request_inactive_credential(self):
        """Student receives 400 Bad Request if credential type is inactive."""
        inactive_ctype = CredentialType.objects.create(
            code='INAC', name='Inactive Cert', price=Decimal('10.00'),
            processing_days=1, is_active=False
        )
        self.client.force_authenticate(user=self.student1)
        data = {'credential_type': inactive_ctype.id}
        response = self.client.post(self.url_list, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('credential_type', response.data)

    def test_permission_class_blocks_non_safe_methods(self):
        """
        DELETE/PATCH should be blocked by permission class (403),
        not just ViewSet (405).
        """
        self.client.force_authenticate(user=self.admin)
        response = self.client.delete(self.url_detail1)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        response = self.client.put(self.url_detail1, {'remarks': 'test'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_transition_endpoint_success(self):
        """Registrar can transition PENDING to REQUIREMENTS_VERIFICATION."""
        self.client.force_authenticate(user=self.registrar)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'REQUIREMENTS_VERIFICATION'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'REQUIREMENTS_VERIFICATION')

    def test_staff_can_update_remarks_same_status(self):
        """Staff can update remarks and assign staff on verified requests."""
        self.req1.status = 'PROCESSING'
        self.req1.save()
        self.client.force_authenticate(user=self.staff)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url,
            {
                'status': 'PROCESSING',
                'remarks': '[Assigned to: staff_user] Processing notes'
            },
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'PROCESSING')
        self.assertIn('[Assigned to: staff_user]', self.req1.remarks)
        self.assertEqual(response.data['assigned_staff'], 'staff_user')

    def test_transition_endpoint_student_cancel(self):
        """Student can cancel their own PENDING request."""
        self.client.force_authenticate(user=self.student1)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(url, {'status': 'CANCELLED'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'CANCELLED')

    def test_transition_endpoint_unauthorized_role(self):
        """Student cannot transition PENDING to REQUIREMENTS_VERIFICATION."""
        self.client.force_authenticate(user=self.student1)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'REQUIREMENTS_VERIFICATION'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn('permission', str(response.data).lower())

    def test_transition_requires_remarks_for_rejection(self):
        """Registrar rejecting a request without remarks should fail."""
        self.req1.status = 'REQUIREMENTS_VERIFICATION'
        self.req1.save()
        self.client.force_authenticate(user=self.registrar)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(url, {'status': 'REJECTED'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('remarks', response.data[0].lower())

    def test_registrar_can_transition_payment_verified_to_processing(self):
        """Registrar can transition request from PAYMENT_VERIFIED to PROCESSING."""
        self.req1.status = 'PAYMENT_VERIFIED'
        self.req1.save()
        self.client.force_authenticate(user=self.registrar)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'PROCESSING'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'PROCESSING')

    def test_registrar_can_transition_processing_to_ready_for_release(self):
        """Registrar can transition request from PROCESSING to READY_FOR_RELEASE."""
        self.req1.status = 'PROCESSING'
        self.req1.save()
        self.client.force_authenticate(user=self.registrar)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'READY_FOR_RELEASE'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'READY_FOR_RELEASE')

    def test_registrar_can_reject_processing_request_with_remarks(self):
        """Registrar can reject a PROCESSING request when remarks are provided."""
        self.req1.status = 'PROCESSING'
        self.req1.save()
        self.client.force_authenticate(user=self.registrar)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'REJECTED', 'remarks': 'Incomplete records'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'REJECTED')
        self.assertEqual(self.req1.remarks, 'Incomplete records')

    def test_registrar_reject_without_remarks_fails(self):
        """Registrar rejecting a PROCESSING request without remarks fails."""
        self.req1.status = 'PROCESSING'
        self.req1.save()
        self.client.force_authenticate(user=self.registrar)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'REJECTED'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'PROCESSING')

    def test_student_cannot_perform_registrar_transitions(self):
        """Student cannot transition request to PROCESSING or READY_FOR_RELEASE."""
        self.req1.status = 'PAYMENT_VERIFIED'
        self.req1.save()
        self.client.force_authenticate(user=self.student1)
        url = reverse('credentialrequest-transition', kwargs={'pk': self.req1.pk})
        response = self.client.patch(
            url, {'status': 'PROCESSING'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_verification_to_processing_and_staff_visibility(self):
        """
        Registrar verifies a request into PROCESSING:
        - It transitions to PROCESSING.
        - Staff can view the unassigned request in their queryset.
        - Registrar can assign staff to the PROCESSING request.
        - Staff can view the assigned request in their queryset.
        """
        self.req1.status = 'FOR_VERIFICATION'
        self.req1.save()

        # Before verification: Staff cannot see unverified requests
        self.client.force_authenticate(user=self.staff)
        res_before = self.client.get(self.url_list)
        self.assertEqual(res_before.status_code, status.HTTP_200_OK)
        staff_req_ids = [r['id'] for r in res_before.data]
        self.assertNotIn(str(self.req1.id), staff_req_ids)

        # Registrar verifies request -> transitions to PROCESSING
        self.client.force_authenticate(user=self.registrar)
        url_trans = reverse(
            'credentialrequest-transition', kwargs={'pk': self.req1.pk}
        )
        res_trans = self.client.patch(
            url_trans, {'status': 'PROCESSING'}, format='json'
        )
        self.assertEqual(res_trans.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'PROCESSING')

        # After verification: Staff sees unassigned request in staff queryset
        self.client.force_authenticate(user=self.staff)
        res_after = self.client.get(self.url_list)
        self.assertEqual(res_after.status_code, status.HTTP_200_OK)
        staff_req_ids = [r['id'] for r in res_after.data]
        self.assertIn(str(self.req1.id), staff_req_ids)

        # Registrar assigns staff to the PROCESSING request (lock guard unlocked)
        self.client.force_authenticate(user=self.registrar)
        res_assign = self.client.patch(
            url_trans,
            {'status': 'PROCESSING', 'assigned_staff': self.staff.username},
            format='json'
        )
        self.assertEqual(res_assign.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.assigned_staff, self.staff)

        # Staff can see it in assigned queue
        self.client.force_authenticate(user=self.staff)
        res_assigned = self.client.get(self.url_list, {'assigned_only': 'true'})
        self.assertEqual(res_assigned.status_code, status.HTTP_200_OK)
        assigned_ids = [r['id'] for r in res_assigned.data]
        self.assertIn(str(self.req1.id), assigned_ids)

    def test_payment_verified_appears_in_staff_queue(self):
        """Staff queryset includes PAYMENT_VERIFIED requests."""
        self.req1.status = 'PAYMENT_PENDING'
        self.req1.save()

        self.client.force_authenticate(user=self.registrar)
        url_trans = reverse(
            'credentialrequest-transition', kwargs={'pk': self.req1.pk}
        )
        res = self.client.patch(
            url_trans, {'status': 'PAYMENT_VERIFIED'}, format='json'
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'PAYMENT_VERIFIED')

        # Staff gets the request in list
        self.client.force_authenticate(user=self.staff)
        res_staff = self.client.get(self.url_list)
        self.assertEqual(res_staff.status_code, status.HTTP_200_OK)
        staff_ids = [r['id'] for r in res_staff.data]
        self.assertIn(str(self.req1.id), staff_ids)

    def test_past_release_date_rejected(self):
        """Setting a past release_date raises validation error."""
        from datetime import date, timedelta
        self.req1.status = 'PENDING'
        self.req1.save()

        self.client.force_authenticate(user=self.registrar)
        url_trans = reverse(
            'credentialrequest-transition', kwargs={'pk': self.req1.pk}
        )
        past_date = (date.today() - timedelta(days=2)).isoformat()
        res = self.client.patch(
            url_trans,
            {'status': 'PAYMENT_PENDING', 'release_date': past_date},
            format='json'
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Release date cannot be in the past', str(res.data))

        # Future date succeeds
        future_date = (date.today() + timedelta(days=5)).isoformat()
        res_ok = self.client.patch(
            url_trans,
            {'status': 'PAYMENT_PENDING', 'release_date': future_date},
            format='json'
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)


class RequirementDocumentAPITests(APITestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        super().setUpClass()
        cls.temp_media_dir = tempfile.mkdtemp()
        from credentials.storage import private_storage
        cls.original_private_location = private_storage.location
        private_storage.location = cls.temp_media_dir

    @classmethod
    def tearDownClass(cls):
        import shutil
        from credentials.storage import private_storage
        private_storage.location = cls.original_private_location
        shutil.rmtree(cls.temp_media_dir, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.student1 = User.objects.create_user(
            username='stud1', email='s1@test.com', password='p', role=Role.STUDENT
        )
        self.student2 = User.objects.create_user(
            username='stud2', email='s2@test.com', password='p', role=Role.STUDENT
        )
        self.admin = User.objects.create_user(
            username='admin1', email='a@test.com', password='p', role=Role.ADMIN
        )

        self.ctype = CredentialType.objects.create(
            code='TOR', name='Transcript', price=Decimal('150.00'), processing_days=5
        )

        self.req1 = CredentialRequest.objects.create(
            user=self.student1, credential_type=self.ctype
        )
        self.req2 = CredentialRequest.objects.create(
            user=self.student2, credential_type=self.ctype
        )

        self.url_list = reverse('requirementdocument-list')

    def test_student_can_upload_valid_document(self):
        self.client.force_authenticate(user=self.student1)
        file_content = b"%PDF-1.4\n%fake pdf content"
        file = SimpleUploadedFile(
            "test.pdf", file_content, content_type="application/pdf"
        )

        data = {
            'request': self.req1.id,
            'document_type': 'ID',
            'file': file
        }
        response = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify Audit Log
        log = AuditLog.objects.filter(action='DOCUMENT_UPLOADED').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.actor, self.student1)
        self.assertEqual(log.new_state['document_type'], 'ID')

    def test_student_cannot_upload_to_others_request(self):
        self.client.force_authenticate(user=self.student1)
        file = SimpleUploadedFile(
            "test.pdf", b"%PDF-1.4\n%fake", content_type="application/pdf"
        )

        data = {
            'request': self.req2.id,  # student2's request
            'document_type': 'ID',
            'file': file
        }
        response = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('request', response.data)

    def test_forbidden_file_extension(self):
        self.client.force_authenticate(user=self.student1)
        file = SimpleUploadedFile(
            "test.exe", b"%PDF-1.4\n%fake", content_type="application/pdf"
        )

        data = {
            'request': self.req1.id,
            'document_type': 'ID',
            'file': file
        }
        response = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('file', response.data)

    def test_forbidden_mime_type(self):
        self.client.force_authenticate(user=self.student1)
        # Fake an executable inside a PDF extension
        file = SimpleUploadedFile(
            "test.pdf", b"MZ\x90\x00\x03\x00", content_type="application/pdf"
        )

        data = {
            'request': self.req1.id,
            'document_type': 'ID',
            'file': file
        }
        response = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('file', response.data)

    def test_oversized_file(self):
        self.client.force_authenticate(user=self.student1)
        # 6MB file
        file = SimpleUploadedFile(
            "test.pdf",
            b"%PDF-1.4\n" + b"x" * (6 * 1024 * 1024),
            content_type="application/pdf"
        )

        data = {
            'request': self.req1.id,
            'document_type': 'ID',
            'file': file
        }
        response = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('file', response.data)

    def test_protected_download(self):
        # Upload a document first
        self.client.force_authenticate(user=self.student1)
        file_content = b"%PDF-1.4\n%content"
        file = SimpleUploadedFile(
            "test.pdf", file_content, content_type="application/pdf"
        )
        data = {'request': self.req1.id, 'document_type': 'ID', 'file': file}
        res = self.client.post(self.url_list, data, format='multipart')
        doc_id = res.data['id']

        download_url = reverse(
            'requirementdocument-download', kwargs={'pk': doc_id}
        )

        # Student1 can download
        dl_res = self.client.get(download_url)
        self.assertEqual(dl_res.status_code, status.HTTP_200_OK)
        self.assertEqual(b"".join(dl_res.streaming_content), file_content)

        # Student2 cannot download (due to queryset/object permissions)
        self.client.force_authenticate(user=self.student2)
        dl_res2 = self.client.get(download_url)
        self.assertEqual(dl_res2.status_code, status.HTTP_404_NOT_FOUND)

        # Admin can download
        self.client.force_authenticate(user=self.admin)
        dl_res3 = self.client.get(download_url)
        self.assertEqual(dl_res3.status_code, status.HTTP_200_OK)

    def test_storage_path_verification(self):
        import os
        self.client.force_authenticate(user=self.student1)
        file_content = b"%PDF-1.4\n%content"
        file = SimpleUploadedFile(
            "test.pdf", file_content, content_type="application/pdf"
        )
        data = {'request': self.req1.id, 'document_type': 'ID', 'file': file}
        res = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        doc_id = res.data['id']
        from .models import RequirementDocument
        from credentials.storage import private_storage
        doc = RequirementDocument.objects.get(id=doc_id)

        # Verify it uses the private storage
        self.assertTrue(doc.file.path.startswith(str(private_storage.location)))
        self.assertTrue(os.path.exists(doc.file.path))


class PaymentAPITests(APITestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        super().setUpClass()
        cls.temp_media_dir = tempfile.mkdtemp()
        from credentials.storage import private_storage
        cls.original_private_location = private_storage.location
        private_storage.location = cls.temp_media_dir

    @classmethod
    def tearDownClass(cls):
        import shutil
        from credentials.storage import private_storage
        private_storage.location = cls.original_private_location
        shutil.rmtree(cls.temp_media_dir, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.student1 = User.objects.create_user(
            username='stud_p1', email='p1@test.com', password='p', role=Role.STUDENT
        )
        self.registrar = User.objects.create_user(
            username='reg_p', email='rp@test.com', password='p', role=Role.REGISTRAR
        )
        self.staff = User.objects.create_user(
            username='staff_p', email='sp@test.com', password='p', role=Role.STAFF
        )
        self.ctype = CredentialType.objects.create(
            code='DIPLOMA', name='Diploma', price=Decimal('500.00'), processing_days=5
        )
        self.req1 = CredentialRequest.objects.create(
            user=self.student1, credential_type=self.ctype, status='PAYMENT_PENDING'
        )
        self.url_list = reverse('payment-list')

    def test_submit_otc_payment(self):
        self.client.force_authenticate(user=self.student1)
        file_content = b"%PDF-1.4\n%content"
        file = SimpleUploadedFile("receipt.pdf", file_content,
                                  content_type="application/pdf")
        data = {
            'request': self.req1.id,
            'amount': '500.00',
            'receipt_reference_number': 'OTC-123',
            'receipt_image': file
        }
        res = self.client.post(self.url_list, data, format='multipart')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data['status'], 'PENDING')

    def test_verify_payment_success(self):
        from .models import Payment
        file = SimpleUploadedFile("receipt.pdf", b"content",
                                  content_type="application/pdf")
        payment = Payment.objects.create(
            request=self.req1, amount=Decimal('500.00'),
            receipt_image=file, status='PENDING'
        )
        # Staff is forbidden from verifying payments
        self.client.force_authenticate(user=self.staff)
        url = reverse('payment-verify', kwargs={'pk': payment.id})
        res = self.client.patch(url, {'action': 'VERIFY'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

        # Registrar verifies payment
        self.client.force_authenticate(user=self.registrar)
        res = self.client.patch(url, {'action': 'VERIFY'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'VERIFIED')
        self.assertEqual(payment.verified_by, self.registrar)

        self.req1.refresh_from_db()
        self.assertEqual(self.req1.status, 'PAYMENT_VERIFIED')

    def test_reject_payment_retry(self):
        from .models import Payment
        file = SimpleUploadedFile("receipt.pdf", b"content",
                                  content_type="application/pdf")
        payment = Payment.objects.create(
            request=self.req1, amount=Decimal('500.00'),
            receipt_image=file, status='PENDING'
        )
        self.client.force_authenticate(user=self.registrar)
        url = reverse('payment-verify', kwargs={'pk': payment.id})
        res = self.client.patch(
            url, {'action': 'REJECT', 'remarks': 'Blurry receipt'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'REJECTED')

        self.req1.refresh_from_db()
        # Request should stay in PAYMENT_PENDING so student can retry
        self.assertEqual(self.req1.status, 'PAYMENT_PENDING')

        # Student submits another payment attempt
        self.client.force_authenticate(user=self.student1)
        file2 = SimpleUploadedFile(
            "receipt2.pdf", b"%PDF-1.4\n%content", content_type="application/pdf")
        data = {
            'request': self.req1.id,
            'amount': '500.00',
            'receipt_image': file2
        }
        res2 = self.client.post(self.url_list, data, format='multipart')
        if res2.status_code != 201:
            print("ERROR DATA:", res2.data)
        self.assertEqual(res2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Payment.objects.filter(request=self.req1).count(), 2)


class StaffWindowCourseIsolationAPITest(APITestCase):
    def setUp(self):
        from accounts.models import RegistrarWindow

        self.window_a = RegistrarWindow.objects.create(
            name='Window A',
            assigned_courses=['BSIT'],
            is_active=True,
        )
        self.window_empty = RegistrarWindow.objects.create(
            name='Window Empty',
            assigned_courses=[],
            is_active=True,
        )

        self.staff_win_a = User.objects.create_user(
            username='staff_win_a',
            password='pw',
            role=Role.STAFF,
            assigned_window=self.window_a,
        )
        self.staff_win_empty = User.objects.create_user(
            username='staff_win_empty',
            password='pw',
            role=Role.STAFF,
            assigned_window=self.window_empty,
        )
        self.staff_no_win = User.objects.create_user(
            username='staff_no_win',
            password='pw',
            role=Role.STAFF,
            assigned_window=None,
        )
        self.registrar = User.objects.create_user(
            username='reg_iso', password='pw', role=Role.REGISTRAR
        )
        self.admin = User.objects.create_user(
            username='admin_iso', password='pw', role=Role.ADMIN
        )

        self.stud_bsit = User.objects.create_user(
            username='stud_bsit',
            password='pw',
            role=Role.STUDENT,
            course_code='bsit',
        )
        self.stud_bsba = User.objects.create_user(
            username='stud_bsba',
            password='pw',
            role=Role.STUDENT,
            course_code='BSBA',
        )

        self.cred_type = CredentialType.objects.create(
            code='TOR_ISO',
            name='Transcript of Records',
            price=Decimal('150.00'),
            processing_days=5,
        )

        self.req_bsit = CredentialRequest.objects.create(
            user=self.stud_bsit,
            credential_type=self.cred_type,
            status=RequestStatus.PAYMENT_VERIFIED,
            course='bsit',
        )
        self.req_bsba = CredentialRequest.objects.create(
            user=self.stud_bsba,
            credential_type=self.cred_type,
            status=RequestStatus.PAYMENT_VERIFIED,
            course='BSBA',
        )
        self.list_url = reverse('credentialrequest-list')

    def test_staff_assigned_window_a_sees_only_bsit_and_gets_403_for_bsba(self):
        self.client.force_authenticate(user=self.staff_win_a)

        # Profile payload includes assigned window info
        me_res = self.client.get(reverse('current-user'))
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.data['assigned_window_name'], 'Window A')
        self.assertEqual(me_res.data['assigned_window_courses'], ['BSIT'])
        self.assertEqual(
            me_res.data['assigned_window_detail']['name'], 'Window A'
        )

        # List returns only BSIT request (case-insensitive)
        res_list = self.client.get(self.list_url)
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        ids = [str(item['id']) for item in res_list.data]
        self.assertIn(str(self.req_bsit.id), ids)
        self.assertNotIn(str(self.req_bsba.id), ids)

        # Can transition BSIT request
        trans_bsit_url = reverse(
            'credentialrequest-transition', kwargs={'pk': self.req_bsit.id}
        )
        res_ok = self.client.patch(
            trans_bsit_url, {'status': 'PROCESSING'}, format='json'
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)

        # Gets 403 Forbidden when attempting to transition BSBA request
        trans_bsba_url = reverse(
            'credentialrequest-transition', kwargs={'pk': self.req_bsba.id}
        )
        res_forbidden = self.client.patch(
            trans_bsba_url, {'status': 'PROCESSING'}, format='json'
        )
        self.assertEqual(res_forbidden.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn('outside your assigned window', str(res_forbidden.data))

    def test_staff_empty_window_sees_empty_and_no_window_fallback(self):
        self.client.force_authenticate(user=self.staff_win_empty)
        res_empty = self.client.get(self.list_url)
        self.assertEqual(res_empty.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_empty.data), 0)

        self.client.force_authenticate(user=self.staff_no_win)
        res_fallback = self.client.get(self.list_url)
        self.assertEqual(res_fallback.status_code, status.HTTP_200_OK)
        ids = [str(item['id']) for item in res_fallback.data]
        self.assertIn(str(self.req_bsit.id), ids)
        self.assertIn(str(self.req_bsba.id), ids)

    def test_admin_and_registrar_see_all_courses_across_windows(self):
        for user in [self.admin, self.registrar]:
            self.client.force_authenticate(user=user)
            res = self.client.get(self.list_url)
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            ids = [str(item['id']) for item in res.data]
            self.assertIn(str(self.req_bsit.id), ids)
            self.assertIn(str(self.req_bsba.id), ids)


class ReleaseReminderTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='rem_admin', email='rem_admin@test.com',
            password='pw', role=Role.ADMIN
        )
        self.staff = User.objects.create_user(
            username='rem_staff', email='rem_staff@test.com',
            password='pw', role=Role.STAFF
        )
        self.student = User.objects.create_user(
            username='rem_student', email='student.rem@ustp.edu.ph',
            password='pw', role=Role.STUDENT,
            first_name='Juan', last_name='Dela Cruz',
        )
        self.cred_type = CredentialType.objects.create(
            code='TOR_REM',
            name='Transcript of Records',
            price=Decimal('150.00'),
            processing_days=5,
        )

    def test_operating_days_skips_weekends(self):
        from datetime import date
        from credentials.services import CredentialRequestService

        # Thursday -> Monday
        self.assertEqual(
            CredentialRequestService.add_operating_days(date(2026, 12, 3), 2),
            date(2026, 12, 7),
        )
        # Friday -> Tuesday
        self.assertEqual(
            CredentialRequestService.add_operating_days(date(2026, 12, 4), 2),
            date(2026, 12, 8),
        )
        # Monday -> Wednesday
        self.assertEqual(
            CredentialRequestService.add_operating_days(date(2026, 12, 7), 2),
            date(2026, 12, 9),
        )

    def test_reminder_command_sends_once_and_ignores_terminal_statuses(self):
        from datetime import date
        from django.core import mail
        from django.core.management import call_command

        # Thursday 2026-12-03 -> target Monday 2026-12-07
        due_req = CredentialRequest.objects.create(
            user=self.student,
            credential_type=self.cred_type,
            status=RequestStatus.PROCESSING,
            release_date=date(2026, 12, 7),
        )
        released_req = CredentialRequest.objects.create(
            user=self.student,
            credential_type=self.cred_type,
            status=RequestStatus.RELEASED,
            release_date=date(2026, 12, 7),
        )
        cancelled_req = CredentialRequest.objects.create(
            user=self.student,
            credential_type=self.cred_type,
            status=RequestStatus.CANCELLED,
            release_date=date(2026, 12, 7),
        )
        far_req = CredentialRequest.objects.create(
            user=self.student,
            credential_type=self.cred_type,
            status=RequestStatus.PROCESSING,
            release_date=date(2026, 12, 10),
        )

        # Dry-run does not send or mutate
        call_command('send_release_reminders', date='2026-12-03', dry_run=True)
        self.assertEqual(len(mail.outbox), 0)
        due_req.refresh_from_db()
        self.assertFalse(due_req.release_reminder_sent)

        # Real run sends exactly 1 email for due_req
        call_command('send_release_reminders', date='2026-12-03')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(due_req.tracking_number, mail.outbox[0].subject)
        self.assertIn(due_req.tracking_number, mail.outbox[0].body)
        self.assertIn('Transcript of Records', mail.outbox[0].body)
        self.assertIn('December 07, 2026', mail.outbox[0].body)

        due_req.refresh_from_db()
        self.assertTrue(due_req.release_reminder_sent)
        self.assertIsNotNone(due_req.release_reminder_sent_at)

        released_req.refresh_from_db()
        cancelled_req.refresh_from_db()
        far_req.refresh_from_db()
        self.assertFalse(released_req.release_reminder_sent)
        self.assertFalse(cancelled_req.release_reminder_sent)
        self.assertFalse(far_req.release_reminder_sent)

        # Idempotency: second run sends 0 additional emails
        call_command('send_release_reminders', date='2026-12-03')
        self.assertEqual(len(mail.outbox), 1)

    def test_admin_send_release_reminders_endpoint_rbac_and_response(self):
        from datetime import date
        from django.core import mail

        CredentialRequest.objects.create(
            user=self.student,
            credential_type=self.cred_type,
            status=RequestStatus.READY_FOR_RELEASE,
            release_date=date(2026, 12, 7),
        )
        url = reverse('credentialrequest-send-release-reminders')

        for non_admin in [self.student, self.staff]:
            self.client.force_authenticate(user=non_admin)
            res_forb = self.client.post(url, {'date': '2026-12-03'}, format='json')
            self.assertEqual(res_forb.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.admin)
        res_ok = self.client.post(url, {'date': '2026-12-03'}, format='json')
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        self.assertEqual(res_ok.data['checked_count'], 1)
        self.assertEqual(res_ok.data['sent_count'], 1)
        self.assertEqual(len(mail.outbox), 1)


class CredentialTypeRBACAndFilteringTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='ct_admin', email='ct_admin@test.com',
            password='pw', role=Role.ADMIN
        )
        self.registrar = User.objects.create_user(
            username='ct_reg', email='ct_reg@test.com',
            password='pw', role=Role.REGISTRAR
        )
        self.student = User.objects.create_user(
            username='ct_stud', email='ct_stud@test.com',
            password='pw', role=Role.STUDENT
        )
        self.active_ct = CredentialType.objects.create(
            code='CT_ACT',
            name='Active Credential',
            price=Decimal('100.00'),
            processing_days=3,
            is_active=True,
        )
        self.inactive_ct = CredentialType.objects.create(
            code='CT_INACT',
            name='Inactive Credential',
            price=Decimal('200.00'),
            processing_days=5,
            is_active=False,
        )
        self.list_url = reverse('credentialtype-list')

    def test_admin_and_registrar_can_crud_deactivate_and_reactivate(self):
        for idx, actor in enumerate([self.admin, self.registrar]):
            self.client.force_authenticate(user=actor)
            code = f'CT_NEW_{idx}'
            res_create = self.client.post(
                self.list_url,
                {
                    'code': code,
                    'name': f'New Credential {idx}',
                    'price': '75.00',
                    'processing_days': 4,
                    'is_active': True,
                },
                format='json',
            )
            self.assertEqual(res_create.status_code, status.HTTP_201_CREATED)
            ct_id = res_create.data['id']
            detail_url = reverse('credentialtype-detail', kwargs={'pk': ct_id})

            # Edit
            res_patch = self.client.patch(
                detail_url, {'price': '90.00'}, format='json'
            )
            self.assertEqual(res_patch.status_code, status.HTTP_200_OK)
            self.assertEqual(res_patch.data['price'], '90.00')

            # Soft-deactivate via DELETE
            res_del = self.client.delete(detail_url)
            self.assertEqual(res_del.status_code, status.HTTP_204_NO_CONTENT)
            ct_obj = CredentialType.objects.get(pk=ct_id)
            self.assertFalse(ct_obj.is_active)

            # Reactivate via PATCH
            res_react = self.client.patch(
                detail_url, {'is_active': True}, format='json'
            )
            self.assertEqual(res_react.status_code, status.HTTP_200_OK)
            ct_obj.refresh_from_db()
            self.assertTrue(ct_obj.is_active)

    def test_student_sees_only_active_and_cannot_request_inactive(self):
        # Historical request referencing inactive credential remains readable
        hist_req = CredentialRequest.objects.create(
            user=self.student,
            credential_type=self.inactive_ct,
            status=RequestStatus.RELEASED,
        )
        StudentClearance.objects.create(
            user=self.student,
            file=SimpleUploadedFile(
                'clear.pdf', b'%PDF-1.4\n%content', content_type='application/pdf'
            ),
            status=ClearanceStatus.APPROVED,
        )

        self.client.force_authenticate(user=self.student)

        # Even with ?include_inactive=true, student only receives active types
        res_list = self.client.get(f"{self.list_url}?include_inactive=true")
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        codes = [item['code'] for item in res_list.data]
        self.assertIn('CT_ACT', codes)
        self.assertNotIn('CT_INACT', codes)

        # Submitting request for inactive credential type returns 400
        res_req = self.client.post(
            reverse('credentialrequest-list'),
            {'credential_type': self.inactive_ct.id},
            format='json',
        )
        self.assertEqual(res_req.status_code, status.HTTP_400_BAD_REQUEST)

        # Historical request remains readable
        res_hist = self.client.get(
            reverse('credentialrequest-detail', kwargs={'pk': hist_req.id})
        )
        self.assertEqual(res_hist.status_code, status.HTTP_200_OK)
        self.assertEqual(res_hist.data['credential_code'], 'CT_INACT')


class StaffProcessAuditAPITests(APITestCase):
    def setUp(self):
        from accounts.models import RegistrarWindow

        self.win_it = RegistrarWindow.objects.create(
            name='Window IT', assigned_courses=['BSIT'], is_active=True
        )
        self.admin = User.objects.create_user(
            username='aud_admin', password='pw', role=Role.ADMIN
        )
        self.registrar = User.objects.create_user(
            username='aud_reg', password='pw', role=Role.REGISTRAR
        )
        self.staff_it = User.objects.create_user(
            username='aud_staff_it',
            password='pw',
            role=Role.STAFF,
            first_name='Elena',
            last_name='Reyes',
            assigned_window=self.win_it,
        )
        self.staff_other = User.objects.create_user(
            username='aud_staff_other', password='pw', role=Role.STAFF
        )
        self.stud_it = User.objects.create_user(
            username='aud_stud_it',
            password='pw',
            role=Role.STUDENT,
            first_name='Marco',
            last_name='Cruz',
            course_code='BSIT',
        )
        self.stud_ba = User.objects.create_user(
            username='aud_stud_ba',
            password='pw',
            role=Role.STUDENT,
            course_code='BSBA',
        )
        self.ct = CredentialType.objects.create(
            code='TOR_AUD',
            name='Transcript of Records',
            price=Decimal('120.00'),
            processing_days=5,
        )
        self.req_it = CredentialRequest.objects.create(
            user=self.stud_it,
            credential_type=self.ct,
            status=RequestStatus.PROCESSING,
            course='BSIT',
        )
        self.req_ba = CredentialRequest.objects.create(
            user=self.stud_ba,
            credential_type=self.ct,
            status=RequestStatus.PROCESSING,
            course='BSBA',
            assigned_staff=self.staff_other,
        )
        self.list_url = reverse('credentialrequest-list')

    def test_admin_and_registrar_can_query_by_staff_id_and_search(self):
        for actor in [self.admin, self.registrar]:
            self.client.force_authenticate(user=actor)
            res = self.client.get(
                f"{self.list_url}?staff_id={self.staff_it.id}&search=Marco"
            )
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            ids = [str(r['id']) for r in res.data]
            self.assertIn(str(self.req_it.id), ids)
            self.assertNotIn(str(self.req_ba.id), ids)
            self.assertEqual(res.data[0]['course_code'], 'BSIT')
            self.assertEqual(res.data[0]['window_name'], 'Window IT')

    def test_student_and_other_staff_cannot_query_another_staff_id(self):
        for unauthorized in [self.stud_it, self.staff_other]:
            self.client.force_authenticate(user=unauthorized)
            res = self.client.get(
                f"{self.list_url}?staff_id={self.staff_it.id}"
            )
            self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
