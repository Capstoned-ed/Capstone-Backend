"""
Django Integration & Security Tests for RegQuest ML Integration Layer.
Tests:
1. Role-Based Access Control: Students forbidden from administrative forecasts
2. Staff & Admin permitted access to forecasting endpoints
3. Fault tolerance when ML microservice is unavailable
"""

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from accounts.models import Role
from credentials.models import CredentialType
from credentials.ml_client import MLClient

User = get_user_model()


class MLIntegrationTests(APITestCase):

    def setUp(self):
        # Create roles
        self.student = User.objects.create_user(
            username="student_user",
            email="student@example.com",
            password="Password123!",
            role=Role.STUDENT
        )
        self.staff = User.objects.create_user(
            username="staff_user",
            email="staff@example.com",
            password="Password123!",
            role=Role.STAFF
        )
        self.admin = User.objects.create_user(
            username="admin_user",
            email="admin@example.com",
            password="Password123!",
            role=Role.ADMIN
        )

        # Create credential type in db
        self.tor_type = CredentialType.objects.create(
            code="TOR",
            name="Transcript of Records",
            price="150.00",
            processing_days=5,
            is_active=True
        )

        self.daily_forecast_url = reverse('admin-daily-forecast')
        self.monthly_workload_url = reverse('admin-monthly-workload')
        self.health_url = reverse('ml-health-status')

    def test_student_forbidden_from_daily_forecasting(self):
        self.client.force_authenticate(user=self.student)
        resp = self.client.get(self.daily_forecast_url)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        resp_post = self.client.post(
            self.daily_forecast_url, {"start_date": "2026-11-09"}
        )
        self.assertEqual(resp_post.status_code, status.HTTP_403_FORBIDDEN)

    def test_student_forbidden_from_monthly_workload(self):
        self.client.force_authenticate(user=self.student)
        resp = self.client.get(self.monthly_workload_url)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_permitted_daily_forecasting(self):
        self.client.force_authenticate(user=self.staff)
        mock_forecast = {
            "status": "success",
            "forecast": [{"date": "2026-11-09", "predicted_requests": 35}],
            "model_version": "daily-forecaster-random_forest-v1"
        }
        with patch.object(
            MLClient, 'forecast_daily_demand', return_value=mock_forecast
        ):
            resp = self.client.get(
                self.daily_forecast_url, {'start_date': '2026-11-09'}
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertEqual(resp.json()["status"], "success")

    def test_admin_permitted_monthly_workload(self):
        self.client.force_authenticate(user=self.admin)
        mock_workload = {
            "status": "success",
            "month": "2026-12",
            "predicted_total_requests": 400,
            "workload_level": "Light"
        }
        with patch.object(
            MLClient, 'forecast_monthly_workload', return_value=mock_workload
        ):
            resp = self.client.get(
                self.monthly_workload_url, {'target_month': '2026-12'}
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertEqual(resp.json()["workload_level"], "Light")

    def test_ml_health_status_endpoint(self):
        self.client.force_authenticate(user=self.staff)
        mock_health = {
            "status": "ok",
            "model_availability": {
                "daily_forecaster": True
            }
        }
        with patch.object(MLClient, 'get_health', return_value=mock_health):
            resp = self.client.get(self.health_url)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertEqual(resp.json()["status"], "ok")

    def test_daily_capacity_spillover_and_staff_window_scoping(self):
        from decimal import Decimal
        from accounts.models import RegistrarWindow
        from credentials.models import (
            CredentialType,
            CredentialRequest,
            RequestStatus,
        )

        win_bsit = RegistrarWindow.objects.create(
            name='Window 1', assigned_courses=['BSIT'], is_active=True
        )
        staff_win = User.objects.create_user(
            username='ml_staff_win',
            password='pw',
            role=Role.STAFF,
            assigned_window=win_bsit,
        )
        registrar = User.objects.create_user(
            username='ml_reg', password='pw', role=Role.REGISTRAR
        )
        stud_bsit = User.objects.create_user(
            username='ml_stud_bsit',
            password='pw',
            role=Role.STUDENT,
            course_code='BSIT',
        )
        stud_bsba = User.objects.create_user(
            username='ml_stud_bsba',
            password='pw',
            role=Role.STUDENT,
            course_code='BSBA',
        )
        ct = CredentialType.objects.create(
            code='TOR_ML',
            name='TOR',
            price=Decimal('100.00'),
            processing_days=5,
        )

        # Create 2 completed BSIT requests and 3 completed BSBA requests today
        for _ in range(2):
            CredentialRequest.objects.create(
                user=stud_bsit,
                credential_type=ct,
                status=RequestStatus.RELEASED,
                course='BSIT',
            )
        for _ in range(3):
            CredentialRequest.objects.create(
                user=stud_bsba,
                credential_type=ct,
                status=RequestStatus.READY_FOR_RELEASE,
                course='BSBA',
            )

        mock_daily = {
            "status": "success",
            "forecast": [
                {
                    "date": "2026-12-01",
                    "weekday": "Tuesday",
                    "predicted_requests": 10,
                },
                {
                    "date": "2026-12-02",
                    "weekday": "Wednesday",
                    "predicted_requests": 10,
                },
            ],
        }
        with patch.object(
            MLClient, 'forecast_daily_demand', return_value=mock_daily
        ):
            # Staff in BSIT window sees expected_processed == 2, unfinished == 8
            self.client.force_authenticate(user=staff_win)
            resp_staff = self.client.get(self.daily_forecast_url)
            self.assertEqual(resp_staff.status_code, status.HTTP_200_OK)
            data_staff = resp_staff.json()
            self.assertEqual(data_staff['expected_requests'], 10)
            self.assertEqual(data_staff['expected_processed'], 2)
            self.assertEqual(data_staff['projected_unfinished'], 8)
            self.assertTrue(data_staff['is_over_capacity'])
            self.assertFalse(data_staff['is_fallback'])
            self.assertEqual(data_staff['workload_classification'], 'Light')

            # Registrar sees all 5 processed requests, unfinished == 5
            self.client.force_authenticate(user=registrar)
            resp_reg = self.client.get(self.daily_forecast_url)
            self.assertEqual(resp_reg.status_code, status.HTTP_200_OK)
            data_reg = resp_reg.json()
            self.assertEqual(data_reg['expected_processed'], 5)
            self.assertEqual(data_reg['projected_unfinished'], 5)

    def test_daily_capacity_clamps_unfinished_at_zero_in_fallback(self):
        mock_unavailable = {"status": "unavailable"}
        with patch.object(
            MLClient, 'forecast_daily_demand', return_value=mock_unavailable
        ):
            self.client.force_authenticate(user=self.staff)
            resp = self.client.get(self.daily_forecast_url)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            data = resp.json()
            self.assertTrue(data['is_fallback'])
            self.assertGreaterEqual(data['projected_unfinished'], 0)
            self.assertEqual(
                data['projected_unfinished'],
                max(0, data['expected_requests'] - data['expected_processed']),
            )
