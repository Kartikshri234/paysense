from django.urls import path
from . import api_views, views

urlpatterns = [
    path("planner/", views.monthly_plan_view, name="monthly_plan"),
    path("ask/", views.ask_ledger_view, name="ask_ledger"),
    path("reports/", views.reports_view, name="reports"),
    path("reports/lock-recurring/", views.lock_recurring_view, name="lock_recurring"),
    path("reports/export-json/", views.reports_export_json_view, name="reports_export_json"),
    path("ml-metrics/", views.ml_metrics_view, name="ml_metrics"),
    path("api/planner/safe-to-spend/", api_views.safe_to_spend_api, name="api_safe_to_spend"),
    path("api/planner/optimize/", api_views.optimize_preview_api, name="api_optimize"),
    path("api/planner/forecast/", api_views.forecast_api, name="api_forecast"),
    path("api/planner/vault/lock/", api_views.lock_vault_api, name="api_vault_lock"),
    path("api/planner/ask/", api_views.ask_ledger_api, name="api_ask_ledger"),
    path("api/ledger/sms-preview/", api_views.sms_preview_api, name="api_sms_preview"),
]
