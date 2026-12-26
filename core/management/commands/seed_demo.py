from django.core.management.base import BaseCommand
from core.models import Kendra, ServiceType


class Command(BaseCommand):
    help = "Seed a demo Kendra and core Maharashtra certificate services."

    def handle(self, *args, **options):
        kendra, created = Kendra.objects.get_or_create(
            code="nashik-setu-01",
            defaults={
                "name": "Shree Ganesh Maha e-Seva Kendra",
                "district": "Nashik",
                "taluka": "Niphad",
                "whatsapp_number": "+919000000001",
            },
        )
        self.stdout.write(f"Kendra ready: {kendra} ({'created' if created else 'exists'})")

        services = [
            {
                "slug": "income-certificate",
                "name_en": "Income Certificate",
                "name_mr": "उत्पन्नाचा दाखला",
                "required_docs_json": ["aadhaar", "ration_card", "income_proof", "photo", "signature"],
                "sla_days": 15,
                "portal_selector_map": {
                    "applicant_name_en": "#txtApplicantNameEn",
                    "applicant_name_mr": "#txtApplicantNameMr",
                    "date_of_birth": "#txtDOB",
                    "gender": "#ddlGender",
                    "mobile_number": "#txtMobile",
                    "district": "#ddlDistrict",
                    "taluka": "#ddlTaluka",
                    "village": "#ddlVillage",
                    "annual_income": "#txtAnnualIncome",
                    "address": "#txtAddress",
                    "pincode": "#txtPincode",
                },
            },
            {
                "slug": "domicile-certificate",
                "name_en": "Domicile Certificate",
                "name_mr": "रहिवाशी / अधिवास दाखला",
                "required_docs_json": ["aadhaar", "ration_card", "leaving_cert", "photo", "signature"],
                "sla_days": 15,
                "portal_selector_map": {
                    "applicant_name_en": "#txtApplicantNameEn",
                    "applicant_name_mr": "#txtApplicantNameMr",
                    "date_of_birth": "#txtDOB",
                    "district": "#ddlDistrict",
                    "taluka": "#ddlTaluka",
                    "village": "#ddlVillage",
                    "address": "#txtAddress",
                    "pincode": "#txtPincode",
                },
            },
            {
                "slug": "caste-certificate",
                "name_en": "Caste Certificate",
                "name_mr": "जातीचा दाखला",
                "required_docs_json": ["aadhaar", "leaving_cert", "ration_card", "photo", "signature"],
                "sla_days": 21,
                "portal_selector_map": {
                    "applicant_name_en": "#txtApplicantNameEn",
                    "applicant_name_mr": "#txtApplicantNameMr",
                    "date_of_birth": "#txtDOB",
                    "district": "#ddlDistrict",
                    "taluka": "#ddlTaluka",
                    "village": "#ddlVillage",
                    "address": "#txtAddress",
                },
            },
        ]

        for svc in services:
            obj, is_new = ServiceType.objects.update_or_create(
                slug=svc["slug"], defaults=svc
            )
            self.stdout.write(f"Service ready: {obj} ({'created' if is_new else 'updated'})")
