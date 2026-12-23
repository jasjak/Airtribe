from django.urls import path

from .views import (
    KBQueryView,
    LoginView,
    RegisterView,
    RotateAPIKeyView,
    UsageSummaryView,
)

urlpatterns = [
    path('auth/register/', RegisterView.as_view(), name='auth-register'),
    path('auth/login/', LoginView.as_view(), name='auth-login'),
    path('auth/rotate-api-key/', RotateAPIKeyView.as_view(), name='auth-rotate-api-key'),
    path('kb/query/', KBQueryView.as_view(), name='kb-query'),
    path('admin/usage-summary/', UsageSummaryView.as_view(), name='admin-usage-summary'),
]
