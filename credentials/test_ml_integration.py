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
        from accounts.models import RegistrarWindow

        win_bsit = RegistrarWindow.objects.create(
            name='Window 1', assigned_courses=['BSIT'], is_active=True
        )
        RegistrarWindow.objects.create(
            name='Window 2', assigned_courses=['BSBA'], is_active=True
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

        # Case 1: Light workload (27 <= 40) -> unfinished == 0 for Registrar
        mock_light = {
            "status": "success",
            "forecast": [
                {
                    "date": "2026-12-01",
                    "weekday": "Tuesday",
                    "predicted_requests": 27,
                },
                {
                    "date": "2026-12-02",
                    "weekday": "Wednesday",
                    "predicted_requests": 27,
                },
            ],
        }
        with patch.object(
            MLClient, 'forecast_daily_demand', return_value=mock_light
        ):
            self.client.force_authenticate(user=registrar)
            resp_reg = self.client.get(self.daily_forecast_url)
            self.assertEqual(resp_reg.status_code, status.HTTP_200_OK)
            data_reg = resp_reg.json()
            self.assertEqual(data_reg['expected_requests'], 27)
            self.assertEqual(data_reg['daily_capacity'], 40)
            self.assertEqual(data_reg['expected_processed'], 27)
            self.assertEqual(data_reg['projected_unfinished'], 0)
            self.assertFalse(data_reg['is_over_capacity'])
            self.assertEqual(data_reg['workload_classification'], 'Light')

            # Staff with 2 active windows scales capacity to 40 / 2 = 20
            self.client.force_authenticate(user=staff_win)
            resp_staff = self.client.get(self.daily_forecast_url)
            self.assertEqual(resp_staff.status_code, status.HTTP_200_OK)
            data_staff = resp_staff.json()
            self.assertEqual(data_staff['daily_capacity'], 20)
            self.assertEqual(data_staff['expected_processed'], 20)
            self.assertEqual(data_staff['projected_unfinished'], 7)
            self.assertTrue(data_staff['is_over_capacity'])

        # Case 2: Moderate workload (50 > 40) -> unfinished == 10 for Registrar
        mock_moderate = {
            "status": "success",
            "forecast": [
                {
                    "date": "2026-12-01",
                    "weekday": "Tuesday",
                    "predicted_requests": 50,
                },
                {
                    "date": "2026-12-02",
                    "weekday": "Wednesday",
                    "predicted_requests": 50,
                },
            ],
        }
        with patch.object(
            MLClient, 'forecast_daily_demand', return_value=mock_moderate
        ):
            self.client.force_authenticate(user=registrar)
            resp_mod = self.client.get(self.daily_forecast_url)
            self.assertEqual(resp_mod.status_code, status.HTTP_200_OK)
            data_mod = resp_mod.json()
            self.assertEqual(data_mod['expected_requests'], 50)
            self.assertEqual(data_mod['daily_capacity'], 40)
            self.assertEqual(data_mod['expected_processed'], 40)
            self.assertEqual(data_mod['projected_unfinished'], 10)
            self.assertTrue(data_mod['is_over_capacity'])
            self.assertEqual(data_mod['workload_classification'], 'Moderate')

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
            self.assertEqual(data['daily_capacity'], 40)
            self.assertEqual(data['projected_unfinished'], 0)
            self.assertFalse(data['is_over_capacity'])
