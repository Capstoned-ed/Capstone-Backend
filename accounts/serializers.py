from django.contrib.auth import get_user_model
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import RegistrarWindow, Role


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    default_error_messages = {
        'no_active_account': 'Invalid credentials.'
    }

    def validate(self, attrs):
        # Allow authenticating with either username or registered email
        username_or_email = attrs.get(self.username_field)
        if username_or_email:
            user = (
                User.objects.filter(email__iexact=username_or_email).first() or
                User.objects.filter(username__iexact=username_or_email).first()
            )
            if user:
                attrs[self.username_field] = user.username
        return super().validate(attrs)

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)

        # Add custom claims
        token['username'] = user.username
        token['role'] = user.role
        token['first_name'] = user.first_name
        token['middle_name'] = getattr(user, 'middle_name', '')
        token['last_name'] = user.last_name
        token['name_extension'] = getattr(user, 'name_extension', '')
        name_parts = [user.first_name, getattr(user, 'middle_name', ''), user.last_name]
        full_name = " ".join(p for p in name_parts if p).strip()
        if getattr(user, 'name_extension', ''):
            full_name = f"{full_name} {user.name_extension}".strip()
        token['full_name'] = full_name or user.username
        token['force_password_change'] = user.force_password_change

        return token


User = get_user_model()


class RegistrarWindowSerializer(serializers.ModelSerializer):
    """
    Serializer for Registrar service windows and their assigned courses.
    """
    assigned_courses = serializers.ListField(
        child=serializers.CharField(max_length=150),
        required=False,
        default=list,
    )

    class Meta:
        model = RegistrarWindow
        fields = [
            'id', 'name', 'description', 'assigned_courses',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_name(self, value):
        clean = str(value or '').strip()
        if not clean:
            raise serializers.ValidationError("Window name cannot be blank.")
        qs = RegistrarWindow.objects.filter(name__iexact=clean)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                f"A window named '{clean}' already exists."
            )
        return clean

    def validate_assigned_courses(self, value):
        if value is None:
            return []
        cleaned = []
        seen = set()
        for item in value:
            course = str(item or '').strip()
            if course and course.lower() not in seen:
                seen.add(course.lower())
                cleaned.append(course)
        return cleaned


class UserSerializer(serializers.ModelSerializer):
    """
    Read-only representation of a User.
    Hides password entirely.
    """
    full_name = serializers.SerializerMethodField()
    assigned_window_name = serializers.SerializerMethodField()
    assigned_window_courses = serializers.SerializerMethodField()
    assigned_window_detail = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'role',
            'first_name', 'middle_name', 'last_name', 'name_extension',
            'full_name', 'course_name', 'course_code',
            'birth_date', 'contact_number', 'year_level',
            'assigned_window', 'assigned_window_name',
            'assigned_window_courses', 'assigned_window_detail',
            'is_active', 'force_password_change',
            'date_joined', 'last_login',
        ]
        read_only_fields = fields

    def get_full_name(self, obj):
        parts = [
            getattr(obj, 'first_name', ''),
            getattr(obj, 'middle_name', ''),
            getattr(obj, 'last_name', ''),
        ]
        name = " ".join(p for p in parts if p).strip()
        ext = getattr(obj, 'name_extension', '')
        if ext:
            name = f"{name} {ext}".strip()
        return name or getattr(obj, 'username', '')

    def get_assigned_window_name(self, obj):
        win = getattr(obj, 'assigned_window', None)
        return win.name if win else None

    def get_assigned_window_courses(self, obj):
        win = getattr(obj, 'assigned_window', None)
        return list(win.assigned_courses or []) if win else []

    def get_assigned_window_detail(self, obj):
        win = getattr(obj, 'assigned_window', None)
        if not win:
            return None
        return {
            'id': str(win.id),
            'name': win.name,
            'description': win.description,
            'assigned_courses': list(win.assigned_courses or []),
            'is_active': win.is_active,
        }


class StaffDirectorySerializer(serializers.ModelSerializer):
    """
    Minimal, non-sensitive serializer for staff assignment dropdowns and
    operational performance matrices.
    Strips all PII (email, phone, birth date, password status, login times).
    """
    full_name = serializers.SerializerMethodField()
    assigned_window_name = serializers.SerializerMethodField()
    assigned_window_courses = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'full_name', 'role',
            'assigned_window', 'assigned_window_name',
            'assigned_window_courses',
        ]
        read_only_fields = fields

    def get_full_name(self, obj):
        parts = [
            getattr(obj, 'first_name', ''),
            getattr(obj, 'middle_name', ''),
            getattr(obj, 'last_name', ''),
        ]
        name = " ".join(p for p in parts if p).strip()
        ext = getattr(obj, 'name_extension', '')
        if ext:
            name = f"{name} {ext}".strip()
        return name or getattr(obj, 'username', '')

    def get_assigned_window_name(self, obj):
        win = getattr(obj, 'assigned_window', None)
        return win.name if win else None

    def get_assigned_window_courses(self, obj):
        win = getattr(obj, 'assigned_window', None)
        return list(win.assigned_courses or []) if win else []


class UserCreateSerializer(serializers.ModelSerializer):
    """
    Validation layer for creating a new user.
    Note: Password hashing is delegated to AccountService.create_user (which calls
    create_user()), so no custom create() override is needed here.
    """
    first_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    middle_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    last_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    name_extension = serializers.CharField(
        max_length=30, required=False, allow_blank=True, default=''
    )
    assigned_window = serializers.PrimaryKeyRelatedField(
        queryset=RegistrarWindow.objects.all(),
        required=False,
        allow_null=True,
    )
    window = serializers.PrimaryKeyRelatedField(
        queryset=RegistrarWindow.objects.all(),
        required=False,
        allow_null=True,
        write_only=True,
    )

    class Meta:
        model = User
        fields = [
            'username', 'email', 'password', 'role',
            'first_name', 'middle_name', 'last_name', 'name_extension',
            'course_name', 'course_code',
            'birth_date', 'contact_number', 'year_level',
            'assigned_window', 'window',
        ]
        extra_kwargs = {
            'password': {'write_only': True, 'required': False},
            'first_name': {'required': False},
            'middle_name': {'required': False},
            'last_name': {'required': False},
            'name_extension': {'required': False},
            'course_name': {'required': False},
            'course_code': {'required': False},
            'birth_date': {'required': False, 'allow_null': True},
            'contact_number': {'required': False},
            'year_level': {'required': False},
        }

    def validate_role(self, value):
        from .models import Role
        val = str(value).strip().lower()
        if val not in Role.values:
            raise serializers.ValidationError(
                f"Invalid role '{value}'. Choices: {', '.join(Role.values)}"
            )
        return val

    def validate(self, attrs):
        if not attrs.get('password'):
            attrs['password'] = attrs.get('username')
        window_alias = attrs.pop('window', None)
        if 'assigned_window' not in attrs and window_alias is not None:
            attrs['assigned_window'] = window_alias
        if attrs.get('role') != Role.STAFF:
            attrs['assigned_window'] = None
        return attrs


class UserUpdateSerializer(serializers.ModelSerializer):
    """
    Validation layer for updating an existing user.
    """
    username = serializers.CharField(
        max_length=150, required=False
    )
    student_id = serializers.CharField(
        max_length=150, required=False, write_only=True
    )
    employee_id = serializers.CharField(
        max_length=150, required=False, write_only=True
    )
    first_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    middle_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    last_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    name_extension = serializers.CharField(
        max_length=30, required=False, allow_blank=True, default=''
    )
    assigned_window = serializers.PrimaryKeyRelatedField(
        queryset=RegistrarWindow.objects.all(),
        required=False,
        allow_null=True,
    )
    window = serializers.PrimaryKeyRelatedField(
        queryset=RegistrarWindow.objects.all(),
        required=False,
        allow_null=True,
        write_only=True,
    )

    class Meta:
        model = User
        fields = [
            'username', 'student_id', 'employee_id',
            'email', 'role', 'first_name', 'middle_name', 'last_name',
            'name_extension',
            'course_name', 'course_code',
            'birth_date', 'contact_number', 'year_level',
            'assigned_window', 'window',
            'is_active',
        ]
        extra_kwargs = {
            'username': {'required': False},
            'first_name': {'required': False},
            'middle_name': {'required': False},
            'last_name': {'required': False},
            'name_extension': {'required': False},
            'course_name': {'required': False},
            'course_code': {'required': False},
            'birth_date': {'required': False, 'allow_null': True},
            'contact_number': {'required': False},
            'year_level': {'required': False},
        }

    def validate(self, attrs):
        student_id_val = attrs.pop('student_id', None)
        employee_id_val = attrs.pop('employee_id', None)
        raw_uid = student_id_val or employee_id_val or attrs.get('username')

        if raw_uid is not None:
            clean_uid = str(raw_uid).strip()
            if not clean_uid:
                raise serializers.ValidationError({
                    'username': "User ID cannot be blank.",
                    'student_id': "Student ID cannot be blank.",
                })
            qs = User.objects.filter(username__iexact=clean_uid)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({
                    'username': (
                        "This User ID is already registered to another user."
                    ),
                    'student_id': (
                        "This User ID is already registered to another user."
                    ),
                })
            attrs['username'] = clean_uid

        if 'window' in attrs:
            window_alias = attrs.pop('window')
            if 'assigned_window' not in attrs:
                attrs['assigned_window'] = window_alias

        effective_role = attrs.get(
            'role',
            getattr(self.instance, 'role', None) if self.instance else None,
        )
        if effective_role != Role.STAFF:
            attrs['assigned_window'] = None

        return super().validate(attrs)


class SelfProfileUpdateSerializer(serializers.ModelSerializer):
    """
    Allows an authenticated user to update their own contact & profile info.
    """
    first_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    middle_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    last_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
    name_extension = serializers.CharField(
        max_length=30, required=False, allow_blank=True, default=''
    )

    class Meta:
        model = User
        fields = [
            'first_name', 'middle_name', 'last_name', 'name_extension',
            'email', 'birth_date', 'contact_number',
            'year_level',
        ]
        extra_kwargs = {
            'first_name': {'required': False},
            'middle_name': {'required': False},
            'last_name': {'required': False},
            'name_extension': {'required': False},
            'email': {'required': False},
            'birth_date': {'required': False, 'allow_null': True},
            'contact_number': {'required': False},
            'year_level': {'required': False},
        }


class PasswordResetRequestSerializer(serializers.Serializer):
    """
    Request payload to trigger an OTP email.
    """
    email = serializers.CharField(
        required=True,
        help_text="Registered email address or username."
    )


class PasswordResetVerifySerializer(serializers.Serializer):
    """
    Payload to verify that an OTP code is valid.
    """
    email = serializers.CharField(required=True)
    otp = serializers.CharField(
        min_length=6,
        max_length=6,
        required=True,
        help_text="6-digit numeric OTP code."
    )


class PasswordResetConfirmSerializer(serializers.Serializer):
    """
    Payload to confirm OTP and set a new password.
    """
    email = serializers.CharField(required=True)
    otp = serializers.CharField(
        min_length=6,
        max_length=6,
        required=True,
        help_text="6-digit numeric OTP code."
    )
    new_password = serializers.CharField(
        min_length=6,
        write_only=True,
        required=True,
        help_text="New password (minimum 6 characters)."
    )


class ChangePasswordSerializer(serializers.Serializer):
    """
    Payload for authenticated user to update their account password.
    """
    current_password = serializers.CharField(
        required=True, write_only=True
    )
    new_password = serializers.CharField(
        min_length=6,
        write_only=True,
        required=True,
        help_text="New password (minimum 6 characters)."
    )
    confirm_password = serializers.CharField(
        min_length=6,
        write_only=True,
        required=True,
        help_text="Confirm new password."
    )

    def validate(self, attrs):
        if attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError(
                {'confirm_password': 'New password and confirmation do not match.'}
            )
        if attrs['current_password'] == attrs['new_password']:
            raise serializers.ValidationError(
                {
                    'new_password': (
                        'New password must be different from current password.'
                    )
                }
            )
        return attrs
