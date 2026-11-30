"""End-to-end flows: patient journey, patient accounts, provider console and access control."""

import secrets

from django.contrib.auth.models import User
import pytest
from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from core.models import CareNeed, Enquiry, Procedure, Provider

DEMO_TEST_VALUE = secrets.token_urlsafe(32)

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo():
    call_command("seed_demo")
    for user in User.objects.all():
        assert not user.has_usable_password()
        user.set_password(DEMO_TEST_VALUE)
        user.save(update_fields=["password"])


@pytest.fixture
def knee(demo):
    return Procedure.objects.get(code="knee-total-arthroplasty")


def search(client, knee):
    client.post(reverse("search"), {
        "submitted_by": "patient", "procedure": knee.pk, "home_country": "GB",
        "available_from": timezone.localdate().isoformat(), "languages": ["en"],
        "budget_eur": "12000", "required_capabilities": ["anticoagulated"],
    })
    return CareNeed.objects.order_by("-created_at").first()


def provider_a_offer(knee):
    return Provider.objects.get(short_label="Provider A").offers.get(procedure=knee)


def test_anonymous_search_and_results(client, knee):
    need = search(client, knee)
    assert need.enquiries.count() == 0
    shell = client.get(need.get_absolute_url()).content.decode()
    assert "skeleton-card" in shell
    body = client.get(need.get_absolute_url() + "?partial=1",
                      headers={"X-Requested-With": "fetch"}).content.decode()
    assert "Clínica Atlântica" in body and "<html" not in body
    full = client.get(need.get_absolute_url() + "?partial=1").content.decode()
    assert "<html" in full and "Clínica Atlântica" in full


def test_sending_a_request_requires_an_account(client, knee):
    need = search(client, knee)
    url = reverse("offer_detail", args=[need.reference, provider_a_offer(knee).pk])
    page = client.get(url).content.decode()
    assert "Sign in to send a request" in page
    resp = client.post(url, {"contact_name": "X", "message": "Hi", "consent": "on"})
    assert resp.status_code == 302 and resp.url.startswith(reverse("login"))
    assert not need.enquiries.exists()


def test_signup_then_send_request_then_follow_it(client, knee, django_capture_on_commit_callbacks):
    need = search(client, knee)
    url = reverse("offer_detail", args=[need.reference, provider_a_offer(knee).pk])
    resp = client.post(f"{reverse('signup')}?next={url}", {
        "full_name": "Test Patient", "email": "Test@Example.org", "password1": DEMO_TEST_VALUE,
        "password2": DEMO_TEST_VALUE, "accept_terms": "on", "next": url,
    })
    assert resp.status_code == 302 and resp.url == url

    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        resp = client.post(url, {"contact_name": "Test Patient", "message": "Hello", "consent": "on"})
    enquiry = Enquiry.objects.get(care_need=need)
    assert resp.url == enquiry.get_absolute_url()
    assert enquiry.patient.email == "test@example.org" and enquiry.contact_email == "test@example.org"
    assert enquiry.match_snapshot["bucket"] in ("potential", "verify")
    assert len(mail.outbox) == 1  # provider notified
    assert "Clínica Atlântica" in client.get(reverse("portal")).content.decode()


def test_enquiry_requires_consent(client, knee):
    need = search(client, knee)
    client.login(username="oliver@example.org", password=DEMO_TEST_VALUE)
    url = reverse("offer_detail", args=[need.reference, provider_a_offer(knee).pk])
    client.post(url, {"contact_name": "X", "message": "Hi"})
    assert not need.enquiries.exists()


def test_cannot_enquire_with_excluded_provider(client, knee):
    need = search(client, knee)
    client.login(username="oliver@example.org", password=DEMO_TEST_VALUE)
    nordic = Provider.objects.get(name="Nordic Joint Clinic").offers.get()  # 0 slots
    client.post(reverse("offer_detail", args=[need.reference, nordic.pk]), {
        "contact_name": "X", "consent": "on",
    })
    assert not Enquiry.objects.filter(offer=nordic, care_need=need).exists()


def test_status_page_is_private_to_its_patient(client, demo):
    enquiry = Enquiry.objects.get(patient__username="amelia@example.org",
                                  offer__provider__short_label="Provider A")
    assert client.get(enquiry.get_absolute_url()).status_code == 302  # to login
    client.login(username="oliver@example.org", password=DEMO_TEST_VALUE)
    assert client.get(enquiry.get_absolute_url()).status_code == 403


def test_staff_cannot_use_patient_login(client, demo):
    resp = client.post(reverse("login"), {"username": "providera", "password": DEMO_TEST_VALUE})
    assert resp.status_code == 200 and "provider console" in resp.content.decode()


def test_provider_reply_notifies_patient_and_shows_unread(client, demo):
    enquiry = Enquiry.objects.get(patient__username="oliver@example.org",
                                  offer__provider__short_label="Provider A")
    client.login(username="providera", password=DEMO_TEST_VALUE)
    mail.outbox.clear()
    url = reverse("admin:core_enquiry_change", args=[enquiry.pk])
    client.post(url, {"status": "assessment_offered", "provider_reply": "Happy to help."})
    enquiry.refresh_from_db()
    assert enquiry.status == "assessment_offered" and enquiry.has_unread_update
    assert [m.to for m in mail.outbox] == [["oliver@example.org"], ["oliver@example.org"]]

    patient = client.__class__()
    patient.login(username="oliver@example.org", password=DEMO_TEST_VALUE)
    assert "New update" in patient.get(reverse("portal")).content.decode()
    patient.get(enquiry.get_absolute_url())
    enquiry.refresh_from_db()
    assert not enquiry.has_unread_update


def test_provider_staff_only_see_their_own_data(client, demo):
    client.login(username="providera", password=DEMO_TEST_VALUE)
    page = client.get(reverse("admin:core_capacityoffer_changelist")).content.decode()
    assert "Clínica Atlântica" in page
    assert "Klinikum Rheinhöhe" not in page
    other = Provider.objects.get(name="Klinikum Rheinhöhe")
    assert client.get(reverse("admin:core_provider_change", args=[other.pk])).status_code == 302


def test_opening_enquiry_marks_it_viewed_and_logs(client, demo):
    client.login(username="providera", password=DEMO_TEST_VALUE)
    enquiry = Enquiry.objects.get(patient__username="sam@example.org")
    assert enquiry.status == Enquiry.Status.SENT
    client.get(reverse("admin:core_enquiry_change", args=[enquiry.pk]))
    enquiry.refresh_from_db()
    assert enquiry.status == Enquiry.Status.VIEWED
    assert enquiry.events.filter(action="Opened the enquiry").exists()
    assert enquiry.provider_updated_at is not None


@pytest.mark.parametrize("username,expected", [
    ("admin", "Verification queue"),
    ("providera", "Profile health"),
])
def test_dashboards_render_per_role(client, demo, username, expected):
    client.login(username=username, password=DEMO_TEST_VALUE)
    page = client.get(reverse("admin:index")).content.decode()
    assert expected in page
    if username == "providera":
        assert "Klinikum Rheinhöhe" not in page  # provider dashboard is scoped too
