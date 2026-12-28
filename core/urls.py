from django.urls import path
from django.contrib.auth.views import LoginView
from . import views

urlpatterns = [
    path("operator-login/", LoginView.as_view(template_name="registration/login.html"), name="operator_login"),
    path("", views.dashboard, name="dashboard"),
    path("export/register.xlsx", views.export_register, name="export_register"),
    path("applications/new/", views.application_create, name="application_create"),
    path("applications/<uuid:pk>/", views.application_detail, name="application_detail"),
    path("applications/<uuid:pk>/purge-raw/", views.delete_application_raw_docs, name="purge_raw_docs"),
    path("documents/<uuid:doc_id>/download/", views.download_processed_document, name="download_document"),
    path("mock-portal/", views.mock_portal, name="mock_portal"),
    path("whatsapp-simulator/", views.whatsapp_simulator, name="whatsapp_simulator"),
    path("webhooks/whatsapp/", views.whatsapp_webhook, name="whatsapp_webhook"),
    path("api/applications/", views.applications_list_api, name="applications_list_api"),
    path("api/applications/<uuid:pk>/autofill/", views.autofill_payload_api, name="autofill_payload_api"),
    path("healthz/", views.healthz, name="healthz"),
]
