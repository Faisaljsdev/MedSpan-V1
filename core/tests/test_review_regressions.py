"""Regression coverage for provider trust, private requests and uncertain data."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.db import IntegrityError, transaction
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from core import matching, services
from core.models import Accreditation, CapacityOffer, CareNeed, Enquiry, Procedure, Provider, ProviderStaff
from core.templatetags.medspan import price_range
from core.tests.test_matching import TODAY, check, need, offer


@pytest.fixture
def records(db):
    procedure = Procedure.objects.create(code="knee", name="Knee replacement", specialty="Orthopaedics")
    providers = [Provider.objects.create(
        name=f"Hospital {i}", country="PT", city="Porto", latitude=41.15, longitude=-8.61,
        contact_email=f"provider{i}@example.org",
    ) for i in range(2)]
    offers = [CapacityOffer.objects.create(
        provider=p, procedure=procedure, slots_available=5,
        earliest_date=timezone.localdate() + timedelta(days=20),
        availability_updated_at=timezone.localdate() - timedelta(days=60),
        capabilities={"anticoagulated": True},
    ) for p in providers]
    staff = User.objects.create(username="provider-review", is_staff=True)
    staff.user_permissions.set(Permission.objects.filter(codename__in=[
        "view_provider", "change_provider", "view_accreditation", "change_accreditation",
        "add_accreditation", "view_capacityoffer", "change_capacityoffer",
    ]))
    ProviderStaff.objects.create(user=staff, provider=providers[0])
    patient = User.objects.create(username="patient-review", email="patient@example.org")
    care_need = CareNeed.objects.create(procedure=procedure, home_country="GB",
                                       required_capabilities=["anticoagulated"])
    return SimpleNamespace(staff=staff, patient=patient, provider=providers[0],
                           offer=offers[0], foreign_offer=offers[1], need=care_need)


def confirmation_url(capacity):
    return f"/admin/core/capacityoffer/{capacity.pk}/confirm_availability/"


def test_availability_confirmation_cannot_write_another_provider(records, client):
    client.force_login(records.staff)
    response = client.post(confirmation_url(records.foreign_offer))
    records.foreign_offer.refresh_from_db()
    assert response.status_code == 404
    assert records.foreign_offer.availability_updated_at == timezone.localdate() - timedelta(days=60)


def test_confirmation_get_is_read_only_and_own_post_works(records, client):
    client.force_login(records.staff)
    response = client.get(confirmation_url(records.offer))
    records.offer.refresh_from_db()
    assert response.status_code == 200
    assert records.offer.availability_updated_at == timezone.localdate() - timedelta(days=60)
    assert b"csrfmiddlewaretoken" in response.content
    assert client.post(confirmation_url(records.offer)).status_code == 302
    records.offer.refresh_from_db()
    assert records.offer.availability_updated_at == timezone.localdate()


def test_confirmation_requires_change_permission(records, client):
    records.staff.user_permissions.set(Permission.objects.filter(codename="view_capacityoffer"))
    client.force_login(records.staff)
    assert client.post(confirmation_url(records.offer)).status_code == 403
    records.offer.refresh_from_db()
    assert records.offer.availability_updated_at < timezone.localdate()


def test_confirmation_rejects_staff_without_provider_link(records, client):
    unlinked = User.objects.create(username="unlinked-review", is_staff=True)
    unlinked.user_permissions.set(Permission.objects.filter(codename="change_capacityoffer"))
    client.force_login(unlinked)
    assert client.post(confirmation_url(records.offer)).status_code == 404


def test_confirmation_enforces_csrf(records):
    client = Client(enforce_csrf_checks=True)
    client.force_login(records.staff)
    assert client.post(confirmation_url(records.offer)).status_code == 403
    client.get(confirmation_url(records.offer))
    response = client.post(confirmation_url(records.offer), {
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    })
    assert response.status_code == 302


def test_provider_edit_invalidates_accreditation_verification(records):
    accreditation = Accreditation.objects.create(
        provider=records.provider, body="Original credential", status="verified",
        valid_until=timezone.localdate() + timedelta(days=10), verified_at=timezone.localdate(),
    )
    request = RequestFactory().post("/admin/")
    request.user = records.staff
    model_admin = admin.site._registry[Provider]
    inline = model_admin.get_inline_instances(request, records.provider)[0]
    FormSet = inline.get_formset(request, records.provider)
    data = {
        "accreditations-TOTAL_FORMS": "1", "accreditations-INITIAL_FORMS": "1",
        "accreditations-0-id": str(accreditation.pk),
        "accreditations-0-provider": str(records.provider.pk),
        "accreditations-0-body": "Changed credential",
        "accreditations-0-valid_until": (timezone.localdate() + timedelta(days=365)).isoformat(),
        "accreditations-0-evidence_note": "New evidence",
    }
    formset = FormSet(request=request, data=data, instance=records.provider, prefix="accreditations")
    assert formset.is_valid(), formset.errors
    model_admin.save_formset(request, None, formset, change=True)
    accreditation.refresh_from_db()
    assert accreditation.body == "Changed credential"
    assert accreditation.status == "self_reported"
    assert accreditation.verified_at is None


def test_ownerless_request_is_not_public_but_medspan_staff_can_view(records, client):
    enquiry = Enquiry.objects.create(
        care_need=records.need, offer=records.offer, patient=None,
        contact_name="Synthetic Patient", contact_email="private@example.org",
        message="Private synthetic request", consent_to_share=True,
    )
    response = client.get(enquiry.get_absolute_url())
    assert response.status_code in (302, 403, 404)
    assert b"private@example.org" not in response.content
    client.force_login(records.patient)
    assert client.get(enquiry.get_absolute_url()).status_code == 403
    client.force_login(records.staff)
    assert client.get(enquiry.get_absolute_url()).status_code == 403
    superuser = User.objects.create(username="medspan-review", is_staff=True, is_superuser=True)
    client.force_login(superuser)
    assert client.get(enquiry.get_absolute_url()).status_code == 200


@pytest.mark.parametrize("value", [[True], [], "anticoagulated", {"anticoagulated": "yes"},
                                   {"anticoagulated": 1}, {"unsupported": True}])
def test_admin_rejects_invalid_capability_shapes(records, value):
    request = RequestFactory().get("/admin/")
    request.user = records.staff
    Form = admin.site._registry[CapacityOffer].get_form(request, records.offer)
    form = Form({
        "provider": records.provider.pk, "procedure": records.offer.procedure_id,
        "status": "active", "currency": "EUR", "slots_available": 5,
        "capabilities": json.dumps(value),
    }, instance=records.offer)
    assert not form.is_valid()
    assert "capabilities" in form.errors


@pytest.mark.parametrize("value", [[True], [], "anticoagulated", {"anticoagulated": "yes"}])
def test_legacy_bad_capabilities_do_not_crash_results_or_detail(records, client, value):
    CapacityOffer.objects.filter(pk=records.offer.pk).update(capabilities=value)
    results = client.get(records.need.get_absolute_url() + "?partial=1")
    detail = client.get(reverse("offer_detail", args=[records.need.reference, records.offer.pk]))
    assert results.status_code == detail.status_code == 200
    assert b"Not stated whether" in detail.content


def test_repeated_request_post_has_one_enquiry_event_and_notification(records, client,
                                                                    django_capture_on_commit_callbacks):
    client.force_login(records.patient)
    url = reverse("offer_detail", args=[records.need.reference, records.offer.pk])
    mail.outbox.clear()
    data = {"contact_name": "Synthetic Patient", "message": "Original request", "consent": "on"}
    with django_capture_on_commit_callbacks(execute=True):
        first = client.post(url, data)
        second = client.post(url, {**data, "message": "Retried request"})
    assert first.status_code == second.status_code == 302
    assert first.url == second.url
    enquiry = Enquiry.objects.get(patient=records.patient, care_need=records.need, offer=records.offer)
    assert enquiry.message == "Original request"
    assert enquiry.events.count() == 1
    assert len(mail.outbox) == 1


def test_database_prevents_duplicate_owned_enquiries(records):
    data = dict(patient=records.patient, care_need=records.need, offer=records.offer,
                contact_name="Synthetic Patient", contact_email="patient@example.org", consent_to_share=True)
    Enquiry.objects.create(**data)
    with pytest.raises(IntegrityError), transaction.atomic():
        Enquiry.objects.create(**data)


@pytest.mark.parametrize("lo,hi,expected_hard", [(9000, None, "pass"), (None, 15000, "unknown")])
def test_incomplete_price_does_not_invent_range_or_ranking_points(lo, hi, expected_hard):
    result = matching.evaluate(need(budget_eur=10000, budget_is_hard=True),
                               offer(price_min=lo, price_max=hi), TODAY)
    assert check(result, "Within budget").outcome == expected_hard
    assert check(result, "Price").outcome == "unknown"
    assert check(result, "Price").points == 0
    assert any("unknown" in flag.text.lower() for flag in result.flags)


def test_known_upper_price_can_prove_budget_fit_without_inventing_minimum():
    result = matching.evaluate(need(budget_eur=10000, budget_is_hard=True),
                               offer(price_min=None, price_max=9000), TODAY)
    assert check(result, "Within budget").outcome == "pass"
    assert check(result, "Price").outcome == "pass"
    assert "up to" in check(result, "Price").detail.lower()


@pytest.mark.parametrize("lo,hi,currency,expected", [
    (9000, None, "EUR", "From 9,000 EUR"),
    (None, 15000, "EUR", "Up to 15,000 EUR"),
    (0, 9000, "EUR", "0-9,000 EUR"),
    (10000, None, "PLN", "From 10,000 PLN (approx. from EUR 2,300)"),
])
def test_price_display_preserves_bounds_and_zero(lo, hi, currency, expected):
    assert price_range(offer(price_min=lo, price_max=hi, currency=currency)) == expected
