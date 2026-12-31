from django.urls import path
from . import views

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("login/", views.login_view, name="login"),
    path("register/", views.register_view, name="register"),
    path("logout/", views.logout_view, name="logout"),
    path("onboarding/", views.onboarding_view, name="onboarding"),
    path("goals/", views.goals_view, name="goals"),
    path("privacy/", views.privacy_view, name="privacy"),
    path("privacy/export/", views.export_my_data_view, name="privacy_export"),
]
