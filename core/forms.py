import pymupdf
from django import forms
from .models import Application, Document, Kendra, KendraMembership, ServiceType
from .services.whatsapp_service import normalize_phone

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".pdf")


class NewApplicationForm(forms.Form):
    kendra = forms.ModelChoiceField(
        queryset=Kendra.objects.filter(is_active=True),
        widget=forms.Select(attrs={"class": "input"}),
    )
    service_type = forms.ModelChoiceField(
        queryset=ServiceType.objects.filter(is_active=True),
        widget=forms.Select(attrs={"class": "input"}),
    )
    mobile_number = forms.CharField(
        max_length=20,
        widget=forms.TextInput(attrs={"class": "input", "placeholder": "+91 98XXXXXXXX"}),
    )
    consent_confirmed = forms.BooleanField(
        required=True,
        label="Citizen accepted Marathi DPDP Act privacy & 15-day auto-delete notice",
    )


    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user and user.is_superuser:
            self.fields["kendra"].queryset = Kendra.objects.filter(is_active=True)
        elif user and user.is_authenticated:
            self.fields["kendra"].queryset = Kendra.objects.filter(
                is_active=True, memberships__user=user
            ).distinct()

    def clean_mobile_number(self):
        # Same +91 format as WhatsApp, so one citizen is not stored twice
        number = normalize_phone(self.cleaned_data["mobile_number"])
        if not (number.startswith("+91") and len(number) == 13 and number[1:].isdigit()):
            raise forms.ValidationError("Enter a 10-digit Indian mobile number.")
        return number


class DocumentUploadForm(forms.Form):
    doc_type = forms.ChoiceField(
        choices=Document.DocType.choices,
        widget=forms.Select(attrs={"class": "input"}),
    )
    file = forms.FileField(
        widget=forms.ClearableFileInput(attrs={"class": "input"}),
    )

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        name = uploaded.name.lower()
        if uploaded.size > MAX_UPLOAD_BYTES:
            raise forms.ValidationError("File is larger than 10 MB.")
        if not name.endswith(ALLOWED_EXTENSIONS):
            raise forms.ValidationError("Only JPG, PNG, WEBP or PDF files are allowed.")
        if name.endswith(".pdf"):
            data = uploaded.read()
            uploaded.seek(0)
            try:
                with pymupdf.open(stream=data, filetype="pdf") as pdf:
                    if not data.startswith(b"%PDF") or pdf.page_count == 0:
                        raise ValueError("not a PDF")
            except Exception:
                raise forms.ValidationError("This PDF is damaged and cannot be opened.")
        return uploaded


class ApplicationReviewForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = [
            "applicant_name_en",
            "applicant_name_mr",
            "date_of_birth",
            "gender",
            "district",
            "taluka",
            "village",
            "pincode",
            "annual_income",
            "masked_aadhaar",
            "address",
            "portal_application_id",
            "operator_notes",
        ]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date", "class": "input"}),
            "address": forms.Textarea(attrs={"rows": 2, "class": "input"}),
            "operator_notes": forms.Textarea(attrs={"rows": 2, "class": "input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            existing = field.widget.attrs.get("class", "")
            if "input" not in existing:
                field.widget.attrs["class"] = f"{existing} input".strip()
