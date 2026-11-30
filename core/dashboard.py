"""Data for the console home page: one dashboard for provider staff, one for MedSpan staff."""

from collections import Counter
from datetime import timedelta
from statistics import median

from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from . import matching, reference
from .models import Accreditation, CapacityOffer, Enquiry, EnquiryEvent, Provider

OPEN_STATUSES = [Enquiry.Status.SENT, Enquiry.Status.VIEWED, Enquiry.Status.INFO_REQUESTED,
                 Enquiry.Status.ASSESSMENT_OFFERED]


def _age_days(day, today):
    return None if day is None else (today - day).days


def _freshness(day, today, stale_after):
    age = _age_days(day, today)
    if age is None:
        return {"state": "never", "text": "Never confirmed"}
    state = "stale" if age > stale_after else "fresh"
    return {"state": state, "text": "today" if age == 0 else f"{age} days ago"}


def _first_response_hours(enquiries):
    """Median hours from a request arriving to the provider's first action."""
    hours = []
    for e in enquiries:
        first = next((ev for ev in e.events.all() if ev.actor != e.contact_name
                      and not ev.action.startswith("Sent information request")), None)
        if first:
            hours.append((first.at - e.created_at).total_seconds() / 3600)
    return round(median(hours), 1) if hours else None


def _enquiry_rows(qs, today_dt):
    names = {"potential": "Potential", "verify": "Needs checks", "excluded": "Excluded"}
    return [{
        "ref": str(e.reference)[:8],
        "url": reverse("admin:core_enquiry_change", args=[e.pk]),
        "who": e.contact_name,
        "provider": e.offer.provider.name,
        "procedure": e.offer.procedure.name,
        "status": e.status,
        "status_label": e.get_status_display(),
        "bucket": e.match_snapshot.get("bucket"),
        "bucket_label": names.get(e.match_snapshot.get("bucket"), "—"),
        "score": e.match_snapshot.get("score"),
        "age": e.created_at,
        "overdue": e.status == Enquiry.Status.SENT and today_dt - e.created_at > timedelta(hours=48),
    } for e in qs]


def provider_dashboard(provider, request):
    today, now = timezone.localdate(), timezone.now()
    enquiries = (Enquiry.objects.filter(offer__provider=provider)
                 .select_related("offer__procedure", "offer__provider").prefetch_related("events"))
    can_view_enquiries = request.user.has_perm("core.view_enquiry") or request.user.has_perm("core.change_enquiry")
    if not can_view_enquiries:
        enquiries = enquiries.none()
    offers = list(provider.offers.select_related("procedure"))
    accreditations = list(provider.accreditations.all())
    enquiry_url = reverse("admin:core_enquiry_changelist")

    new = enquiries.filter(status=Enquiry.Status.SENT).count()
    awaiting = enquiries.filter(status=Enquiry.Status.VIEWED, provider_reply="").count()

    offer_rows = []
    for o in offers:
        fresh = _freshness(o.availability_updated_at, today, matching.STALE_AVAILABILITY_DAYS)
        capabilities = o.capabilities if reference.valid_capabilities(o.capabilities) else {}
        known = sum(1 for v in [o.price_min, o.slots_available, o.earliest_date, o.typical_stay_nights]
                    if v is not None)
        offer_rows.append({
            "procedure": o.procedure.name, "status": o.status, "status_label": o.get_status_display(),
            "slots": o.slots_available, "earliest": o.earliest_date, "fresh": fresh,
            "capabilities": f"{len(capabilities)}/6 declared",
            "complete": round(100 * (known + len(capabilities) / 6) / 5),
            "url": reverse("admin:core_capacityoffer_change", args=[o.pk]),
        })

    # Profile completeness: each item is something patients see as "unknown" when missing.
    checks = [
        ("Languages spoken", reference.valid_languages(provider.languages) and bool(provider.languages)),
        ("International patient desk stated", provider.international_desk is not None),
        ("Description for patients", bool(provider.description)),
        ("Contact email", bool(provider.contact_email)),
        ("At least one accreditation verified", any(a.is_current(today) for a in accreditations)),
        ("Profile verified by MedSpan in the last 180 days",
         provider.profile_verified_at is not None
         and _age_days(provider.profile_verified_at, today) <= matching.STALE_PROFILE_DAYS),
        ("All offers confirmed in the last 30 days", all(r["fresh"]["state"] == "fresh" for r in offer_rows)),
        ("All offers have a published price", all(o.price_min is not None for o in offers)),
    ]
    completeness = round(100 * sum(ok for _, ok in checks) / len(checks))

    todos = []
    if new:
        todos.append({"level": "high", "text": f"{new} new request{'s' if new != 1 else ''} not opened yet",
                      "url": f"{enquiry_url}?status__exact=sent", "cta": "Open"})
    if awaiting:
        todos.append({"level": "high", "text": f"{awaiting} request{'s' if awaiting != 1 else ''} opened but not answered",
                      "url": f"{enquiry_url}?status__exact=viewed", "cta": "Reply"})
    for r in offer_rows:
        if r["fresh"]["state"] != "fresh":
            todos.append({"level": "medium", "text": f"Confirm availability for {r['procedure']} "
                          f"(last confirmed {r['fresh']['text']})", "url": r["url"], "cta": "Update"})
    for a in accreditations:
        if a.status == Accreditation.Status.SELF_REPORTED:
            todos.append({"level": "low", "text": f"Send evidence so MedSpan can verify {a.body}",
                          "url": reverse("admin:core_provider_change", args=[provider.pk]), "cta": "Add"})
        elif a.status == Accreditation.Status.EXPIRED:
            todos.append({"level": "medium", "text": f"{a.body} has expired",
                          "url": reverse("admin:core_provider_change", args=[provider.pk]), "cta": "Update"})

    return {
        "mode": "provider",
        "provider": provider,
        "kpis": [
            {"label": "New requests", "value": new, "hint": "not opened yet", "tone": "alert" if new else ""},
            {"label": "Awaiting your reply", "value": awaiting, "hint": "opened, no answer", "tone": "warn" if awaiting else ""},
            {"label": "Requests this month", "value": enquiries.filter(created_at__gte=now - timedelta(days=30)).count(),
             "hint": "last 30 days"},
            {"label": "Median first response", "value": _fmt_hours(_first_response_hours(enquiries)),
             "hint": "time to first action"},
        ] if can_view_enquiries else [],
        "todos": todos,
        "completeness": completeness,
        "checks": checks,
        "offers": offer_rows,
        "recent": _enquiry_rows(enquiries[:6], now),
        "enquiry_url": enquiry_url if can_view_enquiries else None,
        "add_offer_url": reverse("admin:core_capacityoffer_add"),
        "profile_url": reverse("admin:core_provider_change", args=[provider.pk]),
    }


def _fmt_hours(h):
    if h is None:
        return "—"
    return f"{h:g} h" if h < 48 else f"{round(h / 24, 1):g} d"


def staff_dashboard(request):
    today, now = timezone.localdate(), timezone.now()
    enquiries = Enquiry.objects.select_related("offer__procedure", "offer__provider").prefetch_related("events")
    offers = list(CapacityOffer.objects.select_related("provider", "procedure"))
    stale_offers = [o for o in offers if o.status == CapacityOffer.Status.ACTIVE and _freshness(
        o.availability_updated_at, today, matching.STALE_AVAILABILITY_DAYS)["state"] != "fresh"]

    queue = []
    for a in Accreditation.objects.select_related("provider").exclude(status=Accreditation.Status.VERIFIED):
        queue.append({"kind": "Accreditation", "level": "medium" if a.status == "self_reported" else "high",
                      "text": f"{a.provider.name}: {a.body} is {a.get_status_display().lower()}",
                      "url": reverse("admin:core_provider_change", args=[a.provider_id])})
    for p in Provider.objects.all():
        age = _age_days(p.profile_verified_at, today)
        if age is None or age > matching.STALE_PROFILE_DAYS:
            queue.append({"kind": "Profile", "level": "high" if age is None else "medium",
                          "text": f"{p.name}: profile {'never verified' if age is None else f'last verified {age} days ago'}",
                          "url": reverse("admin:core_provider_change", args=[p.pk])})
    for o in stale_offers:
        f = _freshness(o.availability_updated_at, today, matching.STALE_AVAILABILITY_DAYS)
        queue.append({"kind": "Availability", "level": "medium",
                      "text": f"{o.provider.name}: {o.procedure.name} availability {f['text'].lower()}",
                      "url": reverse("admin:core_capacityoffer_change", args=[o.pk])})

    by_status = Counter(enquiries.values_list("status", flat=True))
    total = sum(by_status.values()) or 1
    status_bars = [{"key": k, "label": label, "count": by_status.get(k, 0),
                    "pct": round(100 * by_status.get(k, 0) / total)} for k, label in Enquiry.Status.choices]

    providers = (Provider.objects.annotate(
        published=Count("offers", filter=Q(offers__status=CapacityOffer.Status.ACTIVE), distinct=True),
        open_requests=Count("offers__enquiries", filter=Q(offers__enquiries__status__in=OPEN_STATUSES), distinct=True),
    ).prefetch_related("offers", "accreditations"))
    provider_rows = []
    for p in providers:
        worst = max((_age_days(o.availability_updated_at, today) or 10_000 for o in p.offers.all()), default=None)
        provider_rows.append({
            "name": p.name, "label": p.short_label, "country": p.country_name, "pilot": p.is_pilot_partner,
            "published": p.published, "open_requests": p.open_requests,
            "fresh": {"state": "never", "text": "No offers"} if worst is None else (
                {"state": "never", "text": "Never"} if worst >= 10_000 else
                {"state": "stale" if worst > matching.STALE_AVAILABILITY_DAYS else "fresh", "text": f"{worst} d"}),
            "verified": any(a.is_current(today) for a in p.accreditations.all()),
            "url": reverse("admin:core_provider_change", args=[p.pk]),
        })

    unanswered = enquiries.filter(status=Enquiry.Status.SENT, created_at__lt=now - timedelta(hours=48)).count()
    return {
        "mode": "staff",
        "kpis": [
            {"label": "Pilot providers", "value": Provider.objects.filter(is_pilot_partner=True).count(),
             "hint": f"of {Provider.objects.count()} in the directory"},
            {"label": "Published offers", "value": sum(1 for o in offers if o.status == "active"),
             "hint": f"{len(stale_offers)} with stale availability", "tone": "warn" if stale_offers else ""},
            {"label": "Requests this week", "value": enquiries.filter(created_at__gte=now - timedelta(days=7)).count(),
             "hint": f"{enquiries.count()} in total"},
            {"label": "Median first response", "value": _fmt_hours(_first_response_hours(enquiries)),
             "hint": f"{unanswered} unopened after 48 h", "tone": "alert" if unanswered else ""},
        ],
        "queue": queue,
        "status_bars": status_bars,
        "providers": provider_rows,
        "recent": _enquiry_rows(enquiries[:8], now),
        "activity": EnquiryEvent.objects.select_related("enquiry__offer__provider").order_by("-at")[:10],
    }


def dashboard_callback(request, context):
    from .admin import staff_provider

    provider = staff_provider(request)
    if provider is None:
        context["dash"] = staff_dashboard(request)
    elif provider:
        context["dash"] = provider_dashboard(provider, request)
    else:
        context["dash"] = {"mode": "none"}
    return context
