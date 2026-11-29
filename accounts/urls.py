from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    UserViewSet,
    CurrentUserView,
    StaffDirectoryView,
    ChangePasswordView,
    RegistrarWindowViewSet,
)

router = DefaultRouter()
router.register(r'users', UserViewSet, basename='user')
router.register(r'windows', RegistrarWindowViewSet, basename='window')

urlpatterns = [
    path('users/me/', CurrentUserView.as_view(), name='current-user'),
    path('auth/me/', CurrentUserView.as_view(), name='current-user-auth'),
    path(
        'users/staff-directory/',
        StaffDirectoryView.as_view(),
        name='staff-directory'
    ),
    path(
        'users/staff/',
        StaffDirectoryView.as_view(),
        name='staff-users-list'
    ),
    path(
        'auth/change-password/',
        ChangePasswordView.as_view(),
        name='change-password'
    ),
    path('', include(router.urls)),
]
