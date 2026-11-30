"""Unfold admin: the console for provider staff and MedSpan staff.

Access control: superusers (MedSpan staff) see everything. Provider staff are
linked to one provider through ProviderStaff and only ever see that
provider's profile, offers and enquiries.
"""

from django.contrib import admin, messages
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin, TabularInline
from unfold.contrib.filters.admin import ChoicesDropdownFilter, RelatedDropdownFilter
from unfold.decorators import action, display
from unfold.forms import AdminPasswordChangeForm, UserChangeForm, UserCreationForm

from . import matching, reference
from .models import (
    Accreditation,
    CapacityOffer,
    CareNeed,
    Enquiry,
    Procedure,
    Provider,
    ProviderStaff,
)
from .services import record_provider_activity


def environment_callback(request):
    return ["Prototype · synthetic data only", "warning"]


def staff_provider(request):
    """The provider a non-superuser works for, or None for MedSpan staff."""
    if request.user.is_superuser:
        return None
    link = getattr(request.user, "provider_staff", None)
    return link.provider if link else False


class ProviderScopedMixin:
    """Limits a ModelAdmin to the logged-in staff member's provider."""

    provider_path = "provider"

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        provider = staff_provider(request)
        if provider is None:
            return qs
        if provider is False:
            return qs.none()
        return qs.filter(**{self.provider_path: provider.pk})

    def has_add_permission(self, request):
        return staff_provider(request) is not False and super().has_add_permission(request)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        provider = staff_provider(request)
        if db_field.name == "provider" and provider is not None:
            kwargs["queryset"] = Provider.objects.filter(pk=provider.pk) if provider else Provider.objects.none()
            if provider:
                kwargs["initial"] = provider.pk
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


admin.site.index_template = "core/admin_dashboard.html"
admin.site.index_title = "Dashboard"

# --- Users -----------------------------------------------------------------

admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    change_password_form = AdminPasswordChangeForm


@admin.register(Group)
class GroupAdmin(BaseGroupAdmin, ModelAdmin):
    pass


@admin.register(ProviderStaff)
class ProviderStaffAdmin(ModelAdmin):
    list_display = ["user", "provider"]
    autocomplete_fields = ["user"]


# --- Supply ----------------------------------------------------------------


@admin.register(Procedure)
class ProcedureAdmin(ModelAdmin):
    list_display = ["name", "code", "specialty"]
    search_fields = ["name", "code", "synonyms"]
    prepopulated_fields = {"code": ["name"]}


class AccreditationInline(TabularInline):
    model = Accreditation
    extra = 0
    fields = ["body", "status", "valid_until", "verified_at", "evidence_note"]

    def get_readonly_fields(self, request, obj=None):
        # Only MedSpan staff can mark something as verified.
        if request.user.is_superuser:
            return []
        return ["status", "verified_at"]


@admin.register(Provider)
class ProviderAdmin(ProviderScopedMixin, ModelAdmin):
    provider_path = "pk"
    list_display = ["name", "short_label", "location", "languages_display", "verification", "pilot"]
    list_filter = ["is_pilot_partner", ("country", ChoicesDropdownFilter)]
    search_fields = ["name", "city"]
    inlines = [AccreditationInline]
    actions_detail = ["mark_profile_verified"]
    fieldsets = [
        (None, {"fields": ["name", "short_label", "is_pilot_partner", "description"]}),
        ("Location", {"fields": ["country", "city", "latitude", "longitude"]}),
        ("Patient services", {"fields": ["languages", "international_desk", "contact_email"]}),
        ("Verification", {"fields": ["profile_verified_at"]}),
    ]

    def get_readonly_fields(self, request, obj=None):
        if request.user.is_superuser:
            return []
        return ["profile_verified_at", "is_pilot_partner", "short_label"]

    def save_formset(self, request, form, formset, change):
        if not request.user.is_superuser and formset.model is Accreditation:
            for accreditation_form in formset.forms:
                if {"body", "valid_until", "evidence_note"} & set(accreditation_form.changed_data):
                    accreditation_form.instance.status = Accreditation.Status.SELF_REPORTED
                    accreditation_form.instance.verified_at = None
        super().save_formset(request, form, formset, change)

    @display(description="Location")
    def location(self, obj):
        return f"{obj.city}, {obj.country_name}"

    @display(description="Languages")
    def languages_display(self, obj):
        return ", ".join(obj.language_names) or "Unknown"

    @display(description="Profile check", label={"ok": "success", "stale": "warning", "never": "danger"})
    def verification(self, obj):
        if not obj.profile_verified_at:
            return "never", "Never verified"
        age = (timezone.localdate() - obj.profile_verified_at).days
        if age > matching.STALE_PROFILE_DAYS:
            return "stale", f"{age} days ago"
        return "ok", f"{age} days ago"

    @display(description="Pilot", boolean=True)
    def pilot(self, obj):
        return obj.is_pilot_partner

    @action(description="Mark profile verified today", permissions=["verify"], icon="verified")
    def mark_profile_verified(self, request, object_id):
        provider = get_object_or_404(self.get_queryset(request), pk=object_id)
        if request.method == "POST":
            provider.profile_verified_at = timezone.localdate()
            provider.save(update_fields=["profile_verified_at"])
            messages.success(request, "Profile marked as verified today.")
            return redirect("admin:core_provider_change", object_id)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET", "POST"])
        return TemplateResponse(request, "admin/core/confirm_profile.html", {
            **self.admin_site.each_context(request), "title": "Confirm profile verification",
            "provider": provider, "opts": self.model._meta,
        })

    def has_verify_permission(self, request, object_id=None):
        return request.user.is_superuser


@admin.register(CapacityOffer)
class CapacityOfferAdmin(ProviderScopedMixin, ModelAdmin):
    list_display = [
        "procedure", "provider", "status_label", "slots_available", "earliest_date",
        "freshness", "price_display",
    ]
    list_filter = [
        ("procedure", RelatedDropdownFilter),
        ("provider", RelatedDropdownFilter),
        ("status", ChoicesDropdownFilter),
    ]
    list_filter_submit = True
    actions_row = ["confirm_availability"]

    def get_list_filter(self, request):
        # A provider filter would reveal other providers' names to provider staff.
        if staff_provider(request) is None:
            return self.list_filter
        return [f for f in self.list_filter if f[0] != "provider"]
    fieldsets = [
        (None, {"fields": ["provider", "procedure", "status"]}),
        ("Availability", {
            "fields": ["slots_available", "earliest_date", "availability_updated_at", "typical_stay_nights"],
            "description": "Saving changes to slots or dates stamps today as the confirmation date.",
        }),
        ("Price", {"fields": [("price_min", "price_max", "currency"), "price_includes"]}),
        ("Clinical capabilities", {
            "fields": ["capabilities", "capability_help"],
            "description": "Only list what you can confirm. Anything you leave out is shown "
            "to patients as unknown, not as yes.",
        }),
        ("Notes", {"fields": ["notes"]}),
    ]
    readonly_fields = ["capability_help", "availability_updated_at"]

    @display(description="Capability codes")
    def capability_help(self, obj):
        return format_html_join(
            "", "<div><code>{}</code> — {}</div>", reference.CAPABILITIES.items()
        )

    @display(description="Status", label={"active": "success", "paused": "danger"})
    def status_label(self, obj):
        return obj.status, obj.get_status_display()

    @display(description="Availability confirmed",
             label={"fresh": "success", "stale": "warning", "never": "danger"})
    def freshness(self, obj):
        if not obj.availability_updated_at:
            return "never", "Never"
        age = (timezone.localdate() - obj.availability_updated_at).days
        state = "stale" if age > matching.STALE_AVAILABILITY_DAYS else "fresh"
        return state, f"{age} days ago"

    @display(description="Price")
    def price_display(self, obj):
        if obj.price_min is None and obj.price_max is None:
            return "On request"
        return f"{obj.price_min or '?'}–{obj.price_max or '?'} {obj.currency}"

    def save_model(self, request, obj, form, change):
        tracked = {"slots_available", "earliest_date", "status"}
        if not change or tracked & set(form.changed_data):
            obj.availability_updated_at = timezone.localdate()
        super().save_model(request, obj, form, change)

    @action(description="Confirm availability is still correct", permissions=["change"],
            icon="event_available")
    def confirm_availability(self, request, object_id):
        offer = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_change_permission(request, offer):
            raise PermissionDenied
        if request.method == "POST":
            offer.availability_updated_at = timezone.localdate()
            offer.save(update_fields=["availability_updated_at"])
            messages.success(request, "Availability confirmed as of today.")
            return redirect("admin:core_capacityoffer_changelist")
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET", "POST"])
        return TemplateResponse(request, "admin/core/confirm_availability.html", {
            **self.admin_site.each_context(request),
            "title": "Confirm availability", "offer": offer, "opts": self.model._meta,
        })


# --- Demand ----------------------------------------------------------------


def _table(rows):
    return format_html(
        "<table>{}</table>",
        format_html_join(
            "",
            "<tr><th style='text-align:left;padding:2px 24px 2px 0;font-weight:600;"
            "white-space:nowrap;vertical-align:top'>{}</th><td style='padding:2px 0'>{}</td></tr>",
            rows,
        ),
    )


STATUS_LABELS = {
    "sent": "info",
    "viewed": "primary",
    "info_requested": "warning",
    "assessment_offered": "success",
    "declined": "danger",
    "closed": "",
}


@admin.register(Enquiry)
class EnquiryAdmin(ProviderScopedMixin, ModelAdmin):
    provider_path = "offer__provider"
    list_display = ["short_ref", "provider_name", "procedure", "status_label", "match_bucket", "created_at"]
    list_filter = [("status", ChoicesDropdownFilter)]
    list_filter_submit = True
    search_fields = ["contact_name", "contact_email"]
    fieldsets = [
        ("Respond", {"fields": ["status", "provider_reply"]}),
        ("Patient request", {"fields": ["contact_name", "contact_email", "message", "consent_to_share"]}),
        ("Care need (as submitted)", {"fields": ["care_need_summary"]}),
        ("Match at the time of sending", {"fields": ["match_explanation"]}),
        ("Audit trail", {"fields": ["audit_trail"]}),
    ]
    readonly_fields = [
        "contact_name", "contact_email", "message", "consent_to_share",
        "care_need_summary", "match_explanation", "audit_trail",
    ]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    @display(description="Ref")
    def short_ref(self, obj):
        return str(obj.reference)[:8]

    @display(description="Provider")
    def provider_name(self, obj):
        return obj.offer.provider.name

    @display(description="Procedure")
    def procedure(self, obj):
        return obj.offer.procedure.name

    @display(description="Status", label=STATUS_LABELS)
    def status_label(self, obj):
        return obj.status, obj.get_status_display()

    @display(description="Match", label={"potential": "success", "verify": "warning", "excluded": "danger"})
    def match_bucket(self, obj):
        bucket = obj.match_snapshot.get("bucket")
        names = {"potential": "Potential", "verify": "Needs checks", "excluded": "Excluded"}
        return bucket, names.get(bucket, "—")

    @display(description="Summary")
    def care_need_summary(self, obj):
        n = obj.care_need
        rows = [
            ("Submitted by", n.get_submitted_by_display()),
            ("Procedure", n.procedure.name),
            ("Lives in", reference.country_name(n.home_country)),
            ("Ready from", n.available_from or "Not stated"),
            ("Needed by", n.needed_by or "Not stated"),
            ("Languages", ", ".join(reference.language_names(n.languages)) or "Not stated"),
            ("Must-haves", ", ".join(reference.CAPABILITIES.get(c, c) for c in n.required_capabilities)
             or "None stated"),
            ("Budget", f"€{n.budget_eur:,}{' (strict)' if n.budget_is_hard else ''}" if n.budget_eur
             else "Not stated"),
        ]
        return _table(rows)

    @display(description="Events")
    def audit_trail(self, obj):
        return _table(
            (f"{e.at:%d %b %Y %H:%M}", f"{e.actor}: {e.action}") for e in obj.events.all()
        )

    @display(description="Explanation")
    def match_explanation(self, obj):
        snap = obj.match_snapshot or {}
        icons = {"pass": "✓", "fail": "✕", "unknown": "?", "partial": "~"}
        checks = format_html_join(
            "", "<li><b>{}</b> {}: {}</li>",
            ((icons.get(c["outcome"], ""), c["criterion"], c["detail"]) for c in snap.get("checks", [])),
        )
        flags = format_html_join(
            "", "<li>⚠ {}</li>", ((f["text"],) for f in snap.get("flags", []))
        )
        return format_html(
            "<p>Preference fit: <b>{}%</b> · about {} km away</p><ul>{}</ul>"
            "<p class='mt-2 font-semibold'>Data-quality flags</p><ul>{}</ul>",
            snap.get("score", "—"), snap.get("distance_km", "—"), checks, flags or "None",
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        enquiry = self.get_object(request, object_id)
        if (request.method == "GET" and enquiry and self.has_view_or_change_permission(request, enquiry)
                and enquiry.status == Enquiry.Status.SENT and staff_provider(request)):
            enquiry.status = Enquiry.Status.VIEWED
            enquiry.save(update_fields=["status", "updated_at"])
            record_provider_activity(enquiry, request.user, "Opened the enquiry", notify=False)
        return super().change_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "status" in form.changed_data:
            record_provider_activity(obj, request.user, f"Status changed to “{obj.get_status_display()}”")
        if "provider_reply" in form.changed_data:
            record_provider_activity(obj, request.user, f"{obj.provider.name} replied to your request")


@admin.register(CareNeed)
class CareNeedAdmin(ModelAdmin):
    list_display = ["short_ref", "procedure", "home_country", "submitted_by", "created_at"]
    list_filter = ["procedure", "submitted_by"]
    readonly_fields = [f.name for f in CareNeed._meta.fields]

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @display(description="Ref")
    def short_ref(self, obj):
        return str(obj.reference)[:8]
