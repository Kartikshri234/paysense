from django.urls import path
from . import views

urlpatterns = [
    path("transactions/", views.transactions_view, name="transactions"),
    path("transactions/add/", views.add_transaction_view, name="add_transaction"),
    path("transactions/<int:tx_id>/category/", views.update_tx_category_view, name="update_tx_category"),
    path("transactions/<int:tx_id>/delete/", views.delete_transaction_view, name="delete_transaction"),
    path("transactions/pair-reimbursement/", views.pair_reimbursement_view, name="pair_reimbursement"),
    path("transactions/<int:tx_id>/unpair/", views.unpair_reimbursement_view, name="unpair_reimbursement"),
    path("transactions/export/", views.export_csv_view, name="export_csv"),
    path("accounts/", views.accounts_view, name="accounts"),
    path("import/", views.import_view, name="import_data"),
    path("import/sample-csv/", views.download_sample_csv_view, name="sample_csv"),
    path("import/gmail/connect/", views.gmail_connect_view, name="gmail_connect"),
    path("import/gmail/callback/", views.gmail_callback_view, name="gmail_callback"),
    path("import/gmail/sync/", views.gmail_sync_view, name="gmail_sync"),
    path("import/gmail/disconnect/", views.gmail_disconnect_view, name="gmail_disconnect"),
]
