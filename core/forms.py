from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.utils import timezone

from . import reference
from .models import CareNeed, Procedure


class CareNeedForm(forms.ModelForm):
    languages = forms.MultipleChoiceField(
        choices=reference.LANGUAGE_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Languages you can talk to the care team in.",
    )
    required_capabilities = forms.MultipleChoiceField(
        choices=reference.CAPABILITY_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Does any of this apply to the patient?",
        help_text="These are must-haves: providers that cannot treat them are excluded.",
    )

    class Meta:
        model = CareNeed
        fields = [
            "submitted_by",
            "procedure",
            "home_country",
            "available_from",
            "needed_by",
            "max_travel_km",
            "budget_eur",
            "budget_is_hard",
            "languages",
            "required_capabilities",
        ]
        labels = {
            "submitted_by": "I am",
            "home_country": "Patient lives in",
            "available_from": "Ready to travel from",
            "needed_by": "Treatment needed by (optional)",
            "max_travel_km": "Maximum travel distance in km (optional)",
            "budget_eur": "Budget in EUR (optional)",
            "budget_is_hard": "Treat this budget as a strict limit",
        }
        help_texts = {
            "needed_by": "If set, providers that cannot treat by this date are excluded.",
            "max_travel_km": "If set, providers further away are excluded.",
        }
        widgets = {
            "submitted_by": forms.RadioSelect,
            "available_from": forms.DateInput(attrs={"type": "date"}),
            "needed_by": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["procedure"].queryset = Procedure.objects.filter(offers__isnull=False).distinct()
        self.fields["procedure"].empty_label = None
        self.fields["procedure"].initial = (
            Procedure.objects.filter(code="knee-total-arthroplasty").values_list("pk", flat=True).first()
        )
        self.fields["available_from"].initial = timezone.localdate()
        self.fields["home_country"].choices = [("", "Select a country")] + reference.COUNTRY_CHOICES
        self.fields["max_travel_km"].widget.attrs.update(min=100, step=100, placeholder="e.g. 2500")
        self.fields["budget_eur"].widget.attrs.update(min=0, step=500, placeholder="e.g. 12000")

    def clean(self):
        data = super().clean()
        start, end = data.get("available_from"), data.get("needed_by")
        today = timezone.localdate()
        if end and end < today:
            self.add_error("needed_by", "This date is in the past.")
        if start and end and end < start:
            self.add_error("needed_by", "Must be after the date you are ready to travel.")
        if data.get("budget_is_hard") and not data.get("budget_eur"):
            self.add_error("budget_eur", "Enter a budget to use it as a strict limit.")
        return data


class EnquiryForm(forms.Form):
    contact_name = forms.CharField(
        label="Name the provider should use", max_length=120,
        help_text="Your name, or the patient's name if you are a referrer.",
    )
    message = forms.CharField(
        label="What would you like to know?",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        initial="Could you confirm whether I could be considered for this procedure, what "
        "assessment you would need, and the total cost including the stay?",
    )
    consent = forms.BooleanField(
        label="I agree that MedSpan shares my contact details, this message and the care need "
        "summary with this provider only.",
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user:
            self.fields["contact_name"].initial = user.get_full_name()

    def clean_message(self):
        return self.cleaned_data["message"].strip()


class PatientSignUpForm(UserCreationForm):
    """Patients and referrers sign up with their email; staff accounts are created by MedSpan."""

    full_name = forms.CharField(
        label="Full name", max_length=150,
        help_text="Shown to providers only when you send them a request.",
    )
    email = forms.EmailField(
        label="Email", help_text="Used to sign in and to tell you when a provider replies."
    )
    accept_terms = forms.BooleanField(
        label="I understand MedSpan shows potential matches only. It is not medical advice and "
        "does not book treatment.",
    )

    class Meta:
        model = User
        fields = ["email"]

    field_order = ["full_name", "email", "password1", "password2", "accept_terms"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].help_text = "At least 8 characters; not too common or only numbers."
        self.fields["password2"].help_text = "Type the same password again."

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(username__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists. Sign in instead.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        first, _, last = self.cleaned_data["full_name"].strip().partition(" ")
        user.username = user.email = self.cleaned_data["email"]
        user.first_name, user.last_name = first, last
        if commit:
            user.save()
        return user


class PatientLoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autofocus": True}))

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.is_staff:
            raise forms.ValidationError(
                "This is a provider or MedSpan staff account. Please sign in through the provider console.",
                code="staff",
            )
