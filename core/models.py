"""Core data model.

Uncertainty is stored explicitly rather than guessed:
- nullable fields mean "unknown" (never "no" and never "yes");
- capabilities are a dict of {code: true/false}; a missing key is unknown;
- every supply-side fact that can go stale carries the date it was last
  confirmed, so the UI can show its age.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils import timezone

from . import reference as ref


class Procedure(models.Model):
    code = models.SlugField(
        unique=True,
        help_text="Short unique code used for matching, lowercase with hyphens, e.g. "
        "knee-total-arthroplasty. Do not change it once offers use it.",
    )
    name = models.CharField(
        max_length=120, help_text="Name shown to patients, e.g. Total knee replacement."
    )
    specialty = models.CharField(max_length=80, help_text="Clinical specialty, e.g. Orthopaedics.")
    synonyms = models.CharField(
        max_length=255,
        blank=True,
        help_text="Other names patients or referrers use, separated by commas, e.g. TKA, knee replacement.",
    )
    clinical_notes = models.TextField(
        blank=True,
        help_text="What providers usually need before accepting a patient, e.g. X-rays, BMI, "
        "medication list.",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


LANGUAGE_CODES_HELP = ", ".join(f"{code} ({name})" for code, name in ref.LANGUAGE_CHOICES)


class Provider(models.Model):
    name = models.CharField(
        max_length=160, help_text="Official hospital or clinic name, as patients will see it."
    )
    short_label = models.CharField(
        max_length=40,
        blank=True,
        help_text="Optional pilot label shown next to the name, e.g. Provider A. Set by MedSpan.",
    )
    country = models.CharField(
        max_length=2, choices=ref.COUNTRY_CHOICES, help_text="Country where treatment takes place."
    )
    city = models.CharField(max_length=80, help_text="City where treatment takes place.")
    latitude = models.FloatField(
        help_text="Hospital latitude in decimal degrees, e.g. 41.15. Used to estimate travel distance."
    )
    longitude = models.FloatField(
        help_text="Hospital longitude in decimal degrees, e.g. -8.61 (west is negative)."
    )
    languages = models.JSONField(
        null=True,
        blank=True,
        help_text="Languages your staff can use with patients, as a list of codes, e.g. "
        '["en", "pt"]. Leave empty if unknown; patients will see "Not listed". '
        f"Codes: {LANGUAGE_CODES_HELP}.",
    )
    international_desk = models.BooleanField(
        null=True,
        help_text="Do you have a team that helps international patients with travel, "
        "paperwork and interpreters? Leave as Unknown if unsure.",
    )
    contact_email = models.EmailField(
        blank=True,
        help_text="Address MedSpan uses about enquiries. Not shown to patients in the prototype.",
    )
    description = models.TextField(
        blank=True,
        help_text="Two or three sentences for patients: specialties, experience, what makes you suitable.",
    )
    profile_verified_at = models.DateField(
        null=True,
        blank=True,
        help_text="Date MedSpan last confirmed this profile with the provider. Set by MedSpan only; "
        "profiles older than 180 days are flagged to patients.",
    )
    is_pilot_partner = models.BooleanField(
        default=False, help_text="Part of the current MedSpan pilot. Set by MedSpan."
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.short_label} · {self.name}" if self.short_label else self.name

    def clean(self):
        super().clean()
        if self.languages is not None and not ref.valid_languages(self.languages):
            raise ValidationError({"languages": "Enter a list of supported language codes, or leave empty if unknown."})

    @property
    def country_name(self):
        return ref.country_name(self.country)

    @property
    def language_names(self):
        return ref.language_names(self.languages)


class Accreditation(models.Model):
    class Status(models.TextChoices):
        VERIFIED = "verified", "Verified by MedSpan"
        SELF_REPORTED = "self_reported", "Self-reported"
        EXPIRED = "expired", "Expired"

    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="accreditations")
    body = models.CharField(
        max_length=120,
        help_text="Accrediting body or licence, e.g. JCI hospital accreditation, ISO 9001, "
        "national hospital licence.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SELF_REPORTED,
        help_text="New entries are Self-reported. MedSpan changes this to Verified after checking "
        "the certificate.",
    )
    valid_until = models.DateField(
        null=True,
        blank=True,
        help_text="Expiry date on the certificate. Leave empty if it does not expire.",
    )
    verified_at = models.DateField(
        null=True, blank=True, help_text="Date MedSpan checked the certificate. Set by MedSpan."
    )
    evidence_note = models.CharField(
        max_length=255,
        blank=True,
        help_text="Certificate number or a link to the public register, so MedSpan can verify it.",
    )

    class Meta:
        ordering = ["provider", "body"]

    def __str__(self):
        return f"{self.body} ({self.get_status_display()})"

    def is_current(self, today=None):
        today = today or timezone.localdate()
        if self.status != self.Status.VERIFIED:
            return False
        return self.valid_until is None or self.valid_until >= today


class CapacityOffer(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Published"
        PAUSED = "paused", "Paused"

    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="offers",
        help_text="Hospital offering this capacity.",
    )
    procedure = models.ForeignKey(
        Procedure, on_delete=models.PROTECT, related_name="offers",
        help_text="Procedure you have capacity for. Ask MedSpan if yours is missing.",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
        help_text="Published offers appear in patient searches. Pause to stop new enquiries "
        "without deleting the offer.",
    )
    capabilities = models.JSONField(
        default=dict,
        blank=True,
        help_text='Which patients you can treat, as {"code": true or false}, e.g. '
        '{"revision_surgery": true, "high_bmi": false}. Leave a code out if you are not sure: '
        "patients see it as unknown, never as yes. Valid codes are listed below.",
    )
    price_min = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Lowest typical total price for a self-paying patient, as a whole number. "
        "Leave empty to show Price on request.",
    )
    price_max = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Highest typical total price. Must be at least the minimum price.",
    )
    currency = models.CharField(
        max_length=3,
        default="EUR",
        help_text="Three-letter currency code: EUR, GBP, PLN or TRY. Converted to EUR for patients.",
    )
    price_includes = models.CharField(
        max_length=255,
        blank=True,
        help_text="What the price covers, e.g. surgery, implant, 4 nights, first physiotherapy sessions.",
    )
    slots_available = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Open slots for international patients in the next 90 days. Enter 0 if none; "
        "leave empty if unknown.",
    )
    earliest_date = models.DateField(
        null=True,
        blank=True,
        help_text="Earliest date a new patient could have surgery, assuming they are accepted.",
    )
    availability_updated_at = models.DateField(
        null=True,
        blank=True,
        help_text="Set automatically when you change slots, dates or status. Older than 30 days "
        "is shown to patients as stale.",
    )
    typical_stay_nights = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Usual number of nights in hospital after surgery."
    )
    notes = models.TextField(
        blank=True, help_text="Internal notes for your team and MedSpan. Not shown to patients."
    )

    class Meta:
        ordering = ["provider", "procedure"]

    def clean(self):
        super().clean()
        if self.capabilities is None:
            self.capabilities = {}
        if not ref.valid_capabilities(self.capabilities):
            raise ValidationError({
                "capabilities": "Enter an object of supported capability codes with true or false "
                "values. Leave an unknown capability out, or use {} when none are known.",
            })

    def __str__(self):
        return f"{self.procedure} at {self.provider}"


class ProviderStaff(models.Model):
    """Links a login to one provider; provider staff only see their own data."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="provider_staff",
        help_text="Login of the staff member. They must have Staff status and be in the "
        "Provider staff group.",
    )
    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="staff",
        help_text="The only provider this person can see and edit.",
    )

    class Meta:
        verbose_name_plural = "provider staff"

    def __str__(self):
        return f"{self.user} @ {self.provider}"


class CareNeed(models.Model):
    """An anonymous description of what a patient needs. No identity is stored here."""

    class SubmittedBy(models.TextChoices):
        PATIENT = "patient", "Patient"
        REFERRER = "referrer", "Referrer acting for a patient"

    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    submitted_by = models.CharField(max_length=10, choices=SubmittedBy.choices, default=SubmittedBy.PATIENT)
    procedure = models.ForeignKey(Procedure, on_delete=models.PROTECT)
    home_country = models.CharField(max_length=2, choices=ref.COUNTRY_CHOICES)
    max_travel_km = models.PositiveIntegerField(null=True, blank=True)
    budget_eur = models.PositiveIntegerField(null=True, blank=True)
    budget_is_hard = models.BooleanField(default=False)
    languages = models.JSONField(default=list, blank=True)
    available_from = models.DateField(null=True, blank=True)
    needed_by = models.DateField(null=True, blank=True)
    required_capabilities = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.procedure} need from {self.home_country} ({str(self.reference)[:8]})"

    def get_absolute_url(self):
        return reverse("results", args=[self.reference])


class Enquiry(models.Model):
    """A request for information sent to a provider. Never a booking."""

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        VIEWED = "viewed", "Viewed by provider"
        INFO_REQUESTED = "info_requested", "Provider needs more information"
        ASSESSMENT_OFFERED = "assessment_offered", "Remote assessment offered"
        DECLINED = "declined", "Provider declined"
        CLOSED = "closed", "Closed"

    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    patient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="enquiries",
        help_text="Patient or referrer account that sent the request.",
    )
    care_need = models.ForeignKey(CareNeed, on_delete=models.PROTECT, related_name="enquiries")
    offer = models.ForeignKey(CapacityOffer, on_delete=models.PROTECT, related_name="enquiries")
    contact_name = models.CharField(max_length=120)
    contact_email = models.EmailField()
    message = models.TextField(blank=True)
    consent_to_share = models.BooleanField()
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.SENT,
        help_text="The patient sees this status on their request page. Nothing is a booking "
        "until you have assessed the patient.",
    )
    provider_reply = models.TextField(
        blank=True,
        help_text="Your answer to the patient, shown on their request page. Do not ask for "
        "medical records here; say how they will be requested securely.",
    )
    match_snapshot = models.JSONField(
        default=dict, help_text="The match explanation exactly as the patient saw it when sending"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    provider_updated_at = models.DateTimeField(
        null=True, blank=True, help_text="Last time the provider viewed, replied or changed the status."
    )
    patient_seen_at = models.DateTimeField(
        null=True, blank=True, help_text="Last time the patient opened this request."
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "enquiries"
        constraints = [
            models.UniqueConstraint(fields=["patient", "care_need", "offer"],
                                    name="unique_patient_need_offer"),
        ]

    def __str__(self):
        return f"Enquiry {str(self.reference)[:8]} → {self.offer.provider}"

    def get_absolute_url(self):
        return reverse("enquiry_status", args=[self.reference])

    @property
    def provider(self):
        return self.offer.provider

    @property
    def has_unread_update(self):
        if not self.provider_updated_at:
            return False
        return self.patient_seen_at is None or self.provider_updated_at > self.patient_seen_at

    @property
    def progress_step(self):
        """1-4: sent, viewed, replied, assessment offered."""
        return {
            self.Status.SENT: 1, self.Status.VIEWED: 2, self.Status.INFO_REQUESTED: 3,
            self.Status.DECLINED: 3, self.Status.CLOSED: 3, self.Status.ASSESSMENT_OFFERED: 4,
        }[self.status]

    @property
    def last_event(self):
        events = list(self.events.all())
        return events[-1] if events else None

    @property
    def is_open(self):
        return self.status not in (self.Status.DECLINED, self.Status.CLOSED)


class EnquiryEvent(models.Model):
    """Append-only audit trail of everything that happens to an enquiry."""

    enquiry = models.ForeignKey(Enquiry, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=120)
    action = models.CharField(max_length=255)

    class Meta:
        ordering = ["at"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.actor}: {self.action}"
