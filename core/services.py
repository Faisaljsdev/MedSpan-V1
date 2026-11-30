"""Glue between Django models and the pure matching engine."""

from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import matching, reference
from .models import CapacityOffer, Enquiry, EnquiryEvent


def need_from_model(care_need):
    return matching.Need(
        procedure_code=care_need.procedure.code,
        home_country=care_need.home_country,
        max_travel_km=care_need.max_travel_km,
        budget_eur=care_need.budget_eur,
        budget_is_hard=care_need.budget_is_hard,
        languages=tuple(care_need.languages or ()),
        available_from=care_need.available_from,
        needed_by=care_need.needed_by,
        required_capabilities=tuple(care_need.required_capabilities or ()),
    )


def facts_from_offer(offer):
    provider = offer.provider
    return matching.OfferFacts(
        offer_id=offer.pk,
        provider_name=provider.name,
        provider_label=provider.short_label,
        procedure_code=offer.procedure.code,
        active=offer.status == CapacityOffer.Status.ACTIVE,
        country=provider.country,
        latitude=provider.latitude,
        longitude=provider.longitude,
        languages=tuple(provider.languages) if reference.valid_languages(provider.languages) else None,
        capabilities=offer.capabilities,
        price_min=offer.price_min,
        price_max=offer.price_max,
        currency=offer.currency,
        slots_available=offer.slots_available,
        earliest_date=offer.earliest_date,
        availability_updated_at=offer.availability_updated_at,
        profile_verified_at=provider.profile_verified_at,
        accreditations=tuple(
            matching.AccreditationFact(a.body, a.status, a.valid_until)
            for a in provider.accreditations.all()
        ),
    )


def candidate_offers(care_need):
    return (
        CapacityOffer.objects.filter(procedure=care_need.procedure)
        .select_related("provider", "procedure")
        .prefetch_related("provider__accreditations")
    )


def run_match(care_need, today=None):
    """Return [(MatchResult, CapacityOffer)] in ranked order."""
    today = today or timezone.localdate()
    offers = {o.pk: o for o in candidate_offers(care_need)}
    results = matching.match(
        need_from_model(care_need), [facts_from_offer(o) for o in offers.values()], today
    )
    return [(r, offers[r.offer.offer_id]) for r in results]


def evaluate_one(care_need, offer, today=None):
    today = today or timezone.localdate()
    return matching.evaluate(need_from_model(care_need), facts_from_offer(offer), today)


@transaction.atomic
def create_enquiry(care_need, offer, result, *, contact_name, contact_email, message, consent,
                   patient):
    enquiry, created = Enquiry.objects.get_or_create(
        patient=patient,
        care_need=care_need,
        offer=offer,
        defaults={
            "contact_name": contact_name,
            "contact_email": contact_email,
            "message": message,
            "consent_to_share": consent,
            "match_snapshot": result.to_snapshot(),
            "patient_seen_at": timezone.now(),
        },
    )
    if not created:
        return enquiry
    EnquiryEvent.objects.create(
        enquiry=enquiry,
        actor=contact_name or "Patient/referrer",
        action=f"Sent information request to {offer.provider.name}",
    )
    if offer.provider.contact_email:
        transaction.on_commit(lambda: send_mail(
            f"New MedSpan enquiry for {offer.procedure.name}",
            f"A new information request is waiting in the MedSpan console "
            f"(reference {str(enquiry.reference)[:8]}).",
            None,
            [offer.provider.contact_email],
        ))
    return enquiry


def log_event(enquiry, user, action):
    actor = user.get_full_name() or user.get_username()
    EnquiryEvent.objects.create(enquiry=enquiry, actor=actor, action=action)


def record_provider_activity(enquiry, user, action, notify=True):
    """Log a provider action, mark the request as updated for the patient and
    (in this prototype) print the notification email to the console."""
    log_event(enquiry, user, action)
    Enquiry.objects.filter(pk=enquiry.pk).update(provider_updated_at=timezone.now())
    if notify and enquiry.contact_email:
        url = reverse("enquiry_status", args=[enquiry.reference])
        send_mail(
            f"Update on your MedSpan request to {enquiry.offer.provider.name}",
            f"{action}.\n\nSee the details in your MedSpan account: {url}",
            None,
            [enquiry.contact_email],
        )


def mark_seen_by_patient(enquiry):
    Enquiry.objects.filter(pk=enquiry.pk).update(patient_seen_at=timezone.now())
