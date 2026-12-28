from django.contrib import admin

from .models import (
    Application,
    AuditLog,
    Citizen,
    Document,
    Kendra,
    KendraMembership,
    ServiceType,
    WhatsAppMessage,
)


class SuperuserOnlyAdmin(admin.ModelAdmin):
    """Keep global admin data and membership management out of operator accounts."""

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


@admin.register(Kendra)
class KendraAdmin(SuperuserOnlyAdmin):
    list_display = ("name", "code", "district", "taluka", "is_active")
    search_fields = ("name", "code", "district", "taluka")


@admin.register(ServiceType)
class ServiceTypeAdmin(SuperuserOnlyAdmin):
    list_display = ("name_en", "name_mr", "slug", "sla_days", "is_active")
    prepopulated_fields = {"slug": ("name_en",)}


@admin.register(Citizen)
class CitizenAdmin(SuperuserOnlyAdmin):
    list_display = ("full_name_en", "mobile_number", "kendra", "consent_given_at")
    search_fields = ("full_name_en", "full_name_mr", "mobile_number")
    list_filter = ("kendra",)


@admin.register(Application)
class ApplicationAdmin(SuperuserOnlyAdmin):
    list_display = ("service_type", "applicant_name_en", "citizen", "status", "portal_application_id", "created_at")
    list_filter = ("status", "service_type", "kendra")
    search_fields = ("applicant_name_en", "applicant_name_mr", "portal_application_id", "citizen__mobile_number")


@admin.register(Document)
class DocumentAdmin(SuperuserOnlyAdmin):
    list_display = ("application", "doc_type", "sanitized_filename", "raw_size_kb", "processed_size_kb", "is_blurry_or_incomplete", "raw_deleted_at")
    list_filter = ("doc_type", "ocr_engine", "is_blurry_or_incomplete")


@admin.register(AuditLog)
class AuditLogAdmin(SuperuserOnlyAdmin):
    list_display = ("created_at", "actor", "action", "kendra")
    list_filter = ("action", "kendra")
    readonly_fields = ("created_at",)


@admin.register(WhatsAppMessage)
class WhatsAppMessageAdmin(SuperuserOnlyAdmin):
    list_display = ("created_at", "direction", "phone_number", "delivery_mode", "wa_message_id")
    list_filter = ("direction", "delivery_mode")
    search_fields = ("phone_number", "body", "wa_message_id")


@admin.register(KendraMembership)
class KendraMembershipAdmin(SuperuserOnlyAdmin):
    list_display = ("user", "kendra", "role", "created_at")
    list_filter = ("role", "kendra")
    search_fields = ("user__username", "kendra__name", "kendra__code")
