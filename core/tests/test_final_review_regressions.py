"""Admin trust boundaries and safe handling of legacy language data."""

import json

import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from core import services
from core.models import CapacityOffer, Enquiry, Provider
from core.tests.test_review_regressions import records


def offer_data(records, provider):
    return {"provider": provider.pk, "procedure": records.offer.procedure_id,
            "status": "active", "currency": "EUR", "slots_available": 3,
            "capabilities": "{}", "_save": "Save"}


def test_unlinked_staff_cannot_add_capacity(records, client):
    user = User.objects.create(username="unlinked-add", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="add_capacityoffer"))
    client.force_login(user)
    count = CapacityOffer.objects.count()
    url = reverse("admin:core_capacityoffer_add")
    assert client.get(url).status_code == 403
    assert client.post(url, offer_data(records, records.foreign_offer.provider)).status_code == 403
    assert CapacityOffer.objects.count() == count


def test_unlinked_staff_provider_choices_are_empty(records):
    request = RequestFactory().get("/admin/")
    request.user = User.objects.create(username="unlinked-choices", is_staff=True)
    field = admin.site._registry[CapacityOffer].formfield_for_foreignkey(
        CapacityOffer._meta.get_field("provider"), request)
    assert not field.queryset.exists()


@pytest.mark.parametrize("superuser", [False, True])
def test_authorized_capacity_add_preserves_provider_scope(records, client, superuser):
    user = records.staff
    user.is_superuser = superuser
    user.save(update_fields=["is_superuser"])
    user.user_permissions.add(Permission.objects.get(codename="add_capacityoffer"))
    client.force_login(user)
    url = reverse("admin:core_capacityoffer_add")
    count = CapacityOffer.objects.count()
    foreign = client.post(url, offer_data(records, records.foreign_offer.provider))
    assert foreign.status_code == (302 if superuser else 200)
    assert CapacityOffer.objects.count() == count + int(superuser)
    assert client.post(url, offer_data(records, records.provider)).status_code == 302
    assert CapacityOffer.objects.count() == count + int(superuser) + 1


BAD_LANGUAGES = [123, 0, False, "en", "", [["en"]], {"en": False}, {}, ["unsupported"], [None]]


@pytest.mark.parametrize("value", BAD_LANGUAGES)
def test_provider_admin_rejects_malformed_languages(records, value):
    request = RequestFactory().get("/admin/")
    request.user = records.staff
    Form = admin.site._registry[Provider].get_form(request, records.provider)
    form = Form({"name": "Hospital", "country": "PT", "city": "Porto",
                 "latitude": 41.15, "longitude": -8.61, "languages": json.dumps(value)},
                instance=records.provider)
    assert not form.is_valid()
    assert "languages" in form.errors


@pytest.mark.parametrize("value", [None, [], ["en", "pt"]])
def test_valid_provider_languages_are_accepted(records, value):
    records.provider.languages = value
    records.provider.international_desk = True
    records.provider.full_clean()


@pytest.mark.parametrize("value", BAD_LANGUAGES)
def test_legacy_language_data_is_unknown_without_crash_or_false_match(records, client, value):
    Provider.objects.filter(pk=records.provider.pk).update(languages=value)
    records.need.languages = ["en"]
    records.need.save(update_fields=["languages"])
    records.offer.refresh_from_db()
    result = services.evaluate_one(records.need, records.offer)
    language = next(c for c in result.preference_checks if c.criterion == "Language")
    assert language.outcome == "unknown"
    assert language.points == 0
    assert any("language" in f.text.lower() for f in result.flags)
    assert client.get(records.need.get_absolute_url() + "?partial=1").status_code == 200
    detail = client.get(reverse("offer_detail", args=[records.need.reference, records.offer.pk]))
    assert detail.status_code == 200
    assert b"Not listed" in detail.content


def profile_url(provider):
    return f"/admin/core/provider/{provider.pk}/mark_profile_verified/"


def test_profile_verification_requires_csrf_post(records):
    client = Client(enforce_csrf_checks=True)
    user = User.objects.create(username="profile-verifier", is_staff=True, is_superuser=True)
    client.force_login(user)
    url = profile_url(records.provider)
    response = client.get(url)
    records.provider.refresh_from_db()
    assert response.status_code == 200
    assert records.provider.profile_verified_at is None
    assert b"csrfmiddlewaretoken" in response.content
    assert client.post(url).status_code == 403
    assert client.post(url, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}).status_code == 302
    records.provider.refresh_from_db()
    assert records.provider.profile_verified_at == timezone.localdate()


@pytest.mark.parametrize("actor", ["anonymous", "provider"])
def test_profile_verification_denies_other_actors(records, client, actor):
    if actor == "provider":
        client.force_login(records.staff)
    for method in (client.get, client.post):
        response = method(profile_url(records.provider))
        assert response.status_code == (302 if actor == "anonymous" else 403)
    records.provider.refresh_from_db()
    assert records.provider.profile_verified_at is None


@pytest.mark.parametrize("permission", [None, "view_enquiry", "change_enquiry"])
def test_enquiry_reads_obey_permissions_before_exposing_or_updating_data(records, client, permission):
    enquiry = Enquiry.objects.create(
        care_need=records.need, offer=records.offer, patient=records.patient,
        contact_name="Private synthetic contact", contact_email="private@example.org",
        consent_to_share=True,
    )
    records.staff.user_permissions.clear()
    if permission:
        records.staff.user_permissions.add(Permission.objects.get(codename=permission))
    client.force_login(records.staff)
    dashboard = client.get(reverse("admin:index"))
    assert dashboard.status_code == 200
    assert (b"Private synthetic contact" in dashboard.content) == bool(permission)
    response = client.get(reverse("admin:core_enquiry_change", args=[enquiry.pk]))
    enquiry.refresh_from_db()
    assert response.status_code == (200 if permission else 403)
    assert enquiry.status == (Enquiry.Status.VIEWED if permission else Enquiry.Status.SENT)
    assert enquiry.events.count() == int(bool(permission))
    assert bool(enquiry.provider_updated_at) == bool(permission)


@pytest.mark.parametrize("value", [123, False, ["unsupported"], {"anticoagulated": "yes"}])
def test_legacy_bad_capabilities_do_not_crash_provider_dashboard(records, client, value):
    CapacityOffer.objects.filter(pk=records.offer.pk).update(capabilities=value)
    client.force_login(records.staff)
    response = client.get(reverse("admin:index"))
    assert response.status_code == 200
    assert b"0/6 declared" in response.content
