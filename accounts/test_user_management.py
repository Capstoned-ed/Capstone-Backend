import pytest
from django.urls import reverse
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient
from accounts.models import Role
from audit.models import AuditLog
from accounts.services import AccountService

User = get_user_model()


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def admin_user():
    return User.objects.create_user(
        username='admin1',
        email='admin1@test.com',
        password='pass',
        role=Role.ADMIN
    )


@pytest.fixture
def student_user():
    return User.objects.create_user(
        username='student1',
        email='student1@test.com',
        password='pass',
        role=Role.STUDENT
    )


@pytest.mark.django_db
class TestAccountService:
    def test_create_user_audits_and_forces_password_change(self, admin_user):
        user = AccountService.create_user(
            actor=admin_user,
            username='new_staff',
            email='staff@test.com',
            password='secure',
            role=Role.STAFF
        )

        assert user.force_password_change is True

        log = AuditLog.objects.get(action='USER_CREATED')
        assert log.actor == admin_user
        assert log.object_id == str(user.id)
        assert log.new_state['username'] == 'new_staff'

    def test_update_user_audits_changes(self, admin_user, student_user):
        AccountService.update_user(
            actor=admin_user,
            user=student_user,
            validated_data={'email': 'updated@test.com'}
        )

        log = AuditLog.objects.get(action='USER_UPDATED')
        assert log.previous_state['email'] == 'student1@test.com'
        assert log.new_state['email'] == 'updated@test.com'

    def test_deactivate_user_audits_soft_delete(self, admin_user, student_user):
        AccountService.deactivate_user(
            actor=admin_user,
            user=student_user
        )

        assert student_user.is_active is False
        log = AuditLog.objects.get(action='USER_DEACTIVATED')
        assert log.previous_state['is_active'] is True
        assert log.new_state['is_active'] is False


@pytest.mark.django_db
class TestUserViewSet:
    def test_admin_can_create_user(self, api_client, admin_user):
        api_client.force_authenticate(user=admin_user)
        url = reverse('user-list')
        data = {
            'username': 'created_by_api',
            'email': 'api@test.com',
            'password': 'pass',
            'role': Role.STUDENT
        }

        response = api_client.post(url, data, format='json')
        assert response.status_code == status.HTTP_201_CREATED
        assert response.data['force_password_change'] is True

        # Verify Audit Log
        assert AuditLog.objects.filter(action='USER_CREATED').exists()

    def test_student_cannot_access_user_api(self, api_client, student_user):
        api_client.force_authenticate(user=student_user)
        url = reverse('user-list')

        response = api_client.get(url)
        assert response.status_code == status.HTTP_403_FORBIDDEN

        response = api_client.post(url, {})
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_delete_performs_soft_delete(self, api_client, admin_user, student_user):
        api_client.force_authenticate(user=admin_user)
        url = reverse('user-detail', kwargs={'pk': student_user.pk})

        response = api_client.delete(url)
        assert response.status_code == status.HTTP_204_NO_CONTENT

        # Record should still exist in DB but be inactive
        student_user.refresh_from_db()
        assert student_user.is_active is False


@pytest.mark.django_db
class TestCurrentUserView:
    def test_current_user_profile(self, api_client, student_user):
        student_user.first_name = "Jane"
        student_user.last_name = "Doe"
        student_user.save()

        api_client.force_authenticate(user=student_user)
        url = reverse('current-user')
        response = api_client.get(url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data['username'] == 'student1'
        assert response.data['full_name'] == 'Jane Doe'

    def test_current_user_patch(self, api_client, student_user):
        api_client.force_authenticate(user=student_user)
        url = reverse('current-user')
        response = api_client.patch(url, {'first_name': 'UpdatedFirst'}, format='json')
        assert response.status_code == status.HTTP_200_OK
        student_user.refresh_from_db()
        assert student_user.first_name == 'UpdatedFirst'

    def test_unauthenticated_cannot_access_me(self, api_client):
        url = reverse('current-user')
        response = api_client.get(url)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
class TestStaffDirectoryView:
    def test_staff_and_registrar_can_access_directory(self, api_client):
        staff = User.objects.create_user(
            username='staff_dir1', password='p', role=Role.STAFF
        )
        registrar = User.objects.create_user(
            username='reg_dir1', password='p', role=Role.REGISTRAR
        )
        admin = User.objects.create_user(
            username='admin_dir1', password='p', role=Role.ADMIN
        )
        student = User.objects.create_user(
            username='stud_dir1', password='p', role=Role.STUDENT
        )

        url = reverse('staff-directory')

        # Staff forbidden from accessing staff directory
        api_client.force_authenticate(user=staff)
        res_staff_dir = api_client.get(url)
        assert res_staff_dir.status_code == status.HTTP_403_FORBIDDEN

        # Staff forbidden from accessing full user list
        user_list_url = reverse('user-list')
        assert api_client.get(user_list_url).status_code == status.HTTP_403_FORBIDDEN
        assert api_client.get(
            f"{user_list_url}?role=STAFF"
        ).status_code == status.HTTP_403_FORBIDDEN

        # Registrar access to minimal staff directory
        api_client.force_authenticate(user=registrar)
        res = api_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        usernames = [u['username'] for u in res.data]
        assert 'staff_dir1' in usernames
        assert 'stud_dir1' not in usernames
        # Verify strict data minimization (no PII leaked)
        first_entry = res.data[0]
        assert set(first_entry.keys()) == {
            'id', 'username', 'full_name', 'role',
            'assigned_window', 'assigned_window_name',
            'assigned_window_courses',
        }
        assert 'email' not in first_entry
        assert 'contact_number' not in first_entry
        assert 'birth_date' not in first_entry

        # Admin access to minimal staff directory
        api_client.force_authenticate(user=admin)
        res_admin = api_client.get(url)
        assert res_admin.status_code == status.HTTP_200_OK

        # Staff users shortcut endpoint
        staff_shortcut_url = reverse('staff-users-list')
        api_client.force_authenticate(user=registrar)
        res_shortcut = api_client.get(staff_shortcut_url)
        assert res_shortcut.status_code == status.HTTP_200_OK

        # Registrar cannot list full users via UserViewSet (Admin only)
        assert api_client.get(user_list_url).status_code == status.HTTP_403_FORBIDDEN

        # Admin can list full users via UserViewSet
        api_client.force_authenticate(user=admin)
        res_admin_users = api_client.get(f"{user_list_url}?role=STAFF")
        assert res_admin_users.status_code == status.HTTP_200_OK

        # Registrar cannot create or modify users via UserViewSet (Admin only)
        api_client.force_authenticate(user=registrar)
        res_create = api_client.post(
            user_list_url,
            {'username': 'unauthorized', 'role': Role.STAFF}
        )
        assert res_create.status_code == status.HTTP_403_FORBIDDEN

        # Student forbidden
        api_client.force_authenticate(user=student)
        assert api_client.get(url).status_code == status.HTTP_403_FORBIDDEN
        assert api_client.get(user_list_url).status_code == status.HTTP_403_FORBIDDEN

        # Unauthenticated unauthorized
        api_client.force_authenticate(user=None)
        assert api_client.get(url).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
class TestSeedAdminCommand:
    def test_seed_admin_fails_without_env_vars(self, monkeypatch):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        monkeypatch.delenv('ADMIN_ID', raising=False)
        monkeypatch.delenv('ADMIN_PASSWORD', raising=False)
        with pytest.raises(CommandError) as exc_info:
            call_command('seed_admin')
        assert (
            "ADMIN_ID and ADMIN_PASSWORD environment variables must be set."
            in str(exc_info.value)
        )

    def test_seed_admin_succeeds_with_env_vars(self, monkeypatch):
        from django.core.management import call_command

        monkeypatch.setenv('ADMIN_ID', '987654')
        monkeypatch.setenv('ADMIN_PASSWORD', 'SecurePass123!')
        monkeypatch.setenv('ADMIN_EMAIL', 'custom_admin@ustp.edu.ph')
        call_command('seed_admin')

        user = User.objects.get(username='987654')
        assert user.role == Role.ADMIN
        assert user.email == 'custom_admin@ustp.edu.ph'
        assert user.check_password('SecurePass123!') is True

    def test_seed_admin_clean_flag_wipes_non_admin_users(self, monkeypatch):
        from django.core.management import call_command

        User.objects.create_user(username='wipe_me1', password='p', role=Role.STUDENT)
        monkeypatch.setenv('ADMIN_ID', 'admin_clean_test')
        monkeypatch.setenv('ADMIN_PASSWORD', 'SecureAdminPass1')
        call_command('seed_admin', clean=True)

        assert not User.objects.filter(username='wipe_me1').exists()
        assert User.objects.filter(username='admin_clean_test').exists()

    def test_seed_admin_clean_seed_env_var_true_wipes_data(self, monkeypatch):
        from django.core.management import call_command

        User.objects.create_user(username='wipe_me2', password='p', role=Role.STUDENT)
        monkeypatch.setenv('ADMIN_ID', 'admin_clean_test2')
        monkeypatch.setenv('ADMIN_PASSWORD', 'SecureAdminPass2')
        monkeypatch.setenv('CLEAN_SEED', 'true')
        call_command('seed_admin')

        assert not User.objects.filter(username='wipe_me2').exists()
        assert User.objects.filter(username='admin_clean_test2').exists()

    def test_seed_admin_clean_seed_false_preserves_data(self, monkeypatch):
        from django.core.management import call_command

        User.objects.create_user(username='keep_me', password='p', role=Role.STUDENT)
        monkeypatch.setenv('ADMIN_ID', 'admin_preserve_test')
        monkeypatch.setenv('ADMIN_PASSWORD', 'SecureAdminPass3')
        monkeypatch.setenv('CLEAN_SEED', 'false')
        call_command('seed_admin')

        assert User.objects.filter(username='keep_me').exists()
        assert User.objects.filter(username='admin_preserve_test').exists()


@pytest.mark.django_db
class TestRegistrarWindowAPI:
    def test_window_crud_rbac_and_staff_provisioning(self, api_client):
        from accounts.models import RegistrarWindow

        admin = User.objects.create_user(
            username='win_admin', password='p', role=Role.ADMIN
        )
        registrar = User.objects.create_user(
            username='win_reg', password='p', role=Role.REGISTRAR
        )
        staff = User.objects.create_user(
            username='win_staff', password='p', role=Role.STAFF
        )
        student = User.objects.create_user(
            username='win_stud', password='p', role=Role.STUDENT
        )

        list_url = reverse('window-list')

        # Unauthenticated blocked
        assert api_client.get(list_url).status_code == status.HTTP_401_UNAUTHORIZED

        # Non-admin cannot create/update/delete windows
        for non_admin in [student, staff, registrar]:
            api_client.force_authenticate(user=non_admin)
            assert api_client.get(list_url).status_code == status.HTTP_200_OK
            res_post = api_client.post(
                list_url,
                {'name': 'Window X', 'assigned_courses': ['BSIT']},
                format='json',
            )
            assert res_post.status_code == status.HTTP_403_FORBIDDEN

        # Admin can create, update, filter, and delete windows
        api_client.force_authenticate(user=admin)
        res_create = api_client.post(
            list_url,
            {
                'name': 'Window 1',
                'description': 'CITC & CEA counter',
                'assigned_courses': ['BSIT', 'BSCS', 'BSIT'],
                'is_active': True,
            },
            format='json',
        )
        assert res_create.status_code == status.HTTP_201_CREATED
        assert res_create.data['name'] == 'Window 1'
        assert res_create.data['assigned_courses'] == ['BSIT', 'BSCS']
        win_id = res_create.data['id']

        detail_url = reverse('window-detail', kwargs={'pk': win_id})
        res_patch = api_client.patch(
            detail_url,
            {'assigned_courses': ['BSIT', 'BSCE'], 'is_active': False},
            format='json',
        )
        assert res_patch.status_code == status.HTTP_200_OK
        assert res_patch.data['is_active'] is False
        assert res_patch.data['assigned_courses'] == ['BSIT', 'BSCE']

        # Filter by ?is_active=true
        res_active = api_client.get(f"{list_url}?is_active=true")
        assert res_active.status_code == status.HTTP_200_OK
        assert len(res_active.data) == 0

        # Reactivate for provisioning test
        api_client.patch(detail_url, {'is_active': True}, format='json')

        # Provisioning STAFF user with assigned_window
        user_list_url = reverse('user-list')
        res_staff_user = api_client.post(
            user_list_url,
            {
                'username': 'staff_win_1',
                'email': 'staff_win_1@ustp.edu.ph',
                'role': Role.STAFF,
                'assigned_window': win_id,
            },
            format='json',
        )
        assert res_staff_user.status_code == status.HTTP_201_CREATED
        assert str(res_staff_user.data['assigned_window']) == str(win_id)
        assert res_staff_user.data['assigned_window_name'] == 'Window 1'

        # Provisioning REGISTRAR user ignores assigned_window
        res_reg_user = api_client.post(
            user_list_url,
            {
                'username': 'reg_win_1',
                'email': 'reg_win_1@ustp.edu.ph',
                'role': Role.REGISTRAR,
                'assigned_window': win_id,
            },
            format='json',
        )
        assert res_reg_user.status_code == status.HTTP_201_CREATED
        assert res_reg_user.data['assigned_window'] is None

        # Changing STAFF user role to REGISTRAR clears assigned_window
        staff_detail_url = reverse(
            'user-detail', kwargs={'pk': res_staff_user.data['id']}
        )
        res_role_change = api_client.patch(
            staff_detail_url,
            {'role': Role.REGISTRAR, 'assigned_window': win_id},
            format='json',
        )
        assert res_role_change.status_code == status.HTTP_200_OK
        assert res_role_change.data['assigned_window'] is None

        # Admin can delete window
        res_del = api_client.delete(detail_url)
        assert res_del.status_code == status.HTTP_204_NO_CONTENT
        assert not RegistrarWindow.objects.filter(pk=win_id).exists()

    def test_inactive_user_filtering_reactivation_and_name_update(self, api_client):
        admin = User.objects.create_user(
            username='act_admin', password='p', role=Role.ADMIN
        )
        staff_user = User.objects.create_user(
            username='test_staff_acc',
            email='test_staff@ustp.edu.ph',
            password='p',
            role=Role.STAFF,
            first_name='Test',
            last_name='Account',
            is_active=False,
        )

        api_client.force_authenticate(user=admin)

        # Staff directory excludes inactive accounts
        dir_res = api_client.get(reverse('staff-directory'))
        assert dir_res.status_code == status.HTTP_200_OK
        assert 'test_staff_acc' not in [u['username'] for u in dir_res.data]

        # /api/users/ returns all with is_active and supports ?is_active= filter
        list_url = reverse('user-list')
        all_res = api_client.get(list_url)
        assert all_res.status_code == status.HTTP_200_OK
        all_items = (
            all_res.data.get('results', [])
            if isinstance(all_res.data, dict)
            else all_res.data
        )
        matched = [u for u in all_items if u['username'] == 'test_staff_acc']
        assert len(matched) == 1
        assert matched[0]['is_active'] is False

        active_res = api_client.get(f"{list_url}?is_active=true")
        active_items = (
            active_res.data.get('results', [])
            if isinstance(active_res.data, dict)
            else active_res.data
        )
        assert 'test_staff_acc' not in [u['username'] for u in active_items]

        # PATCH allows updating first_name, last_name, and reactivating
        detail_url = reverse('user-detail', kwargs={'pk': staff_user.id})
        patch_res = api_client.patch(
            detail_url,
            {'first_name': 'Maria', 'last_name': 'Santos', 'is_active': True},
            format='json',
        )
        assert patch_res.status_code == status.HTTP_200_OK
        assert patch_res.data['first_name'] == 'Maria'
        assert patch_res.data['last_name'] == 'Santos'
        assert patch_res.data['is_active'] is True

        # Now appears in staff directory
        dir_res2 = api_client.get(reverse('staff-directory'))
        assert 'test_staff_acc' in [u['username'] for u in dir_res2.data]
