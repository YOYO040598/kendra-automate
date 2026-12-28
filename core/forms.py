from django import forms
from .models import Application, Document, Kendra, KendraMembership, ServiceType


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


class DocumentUploadForm(forms.Form):
    doc_type = forms.ChoiceField(
        choices=Document.DocType.choices,
        widget=forms.Select(attrs={"class": "input"}),
    )
    file = forms.FileField(
        widget=forms.ClearableFileInput(attrs={"class": "input"}),
    )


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
