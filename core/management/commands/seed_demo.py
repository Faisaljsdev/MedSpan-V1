"""Load the synthetic demo dataset.

Dates are relative to today so that "fresh" and "stale" data stay meaningful
whenever the demo is run. Every provider here is fictional, and each one has
deliberate data-quality problems so the trust features have something to show.
"""

from datetime import timedelta

from django.contrib.auth.models import Group, Permission, User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core import services
from core.models import EnquiryEvent
from core.models import (
    Accreditation,
    CapacityOffer,
    CareNeed,
    Enquiry,
    Procedure,
    Provider,
    ProviderStaff,
)

ADMIN_USERNAME = "admin"

# Provider staff: (username, first name, last name, provider name).
PROVIDER_LOGINS = [
    ("providera", "Ana", "Ribeiro", "Clínica Atlântica"),
    ("rheinhoehe", "Jonas", "Weber", "Klinikum Rheinhöhe"),
    ("sierraclara", "Lucía", "Moreno", "Hospital Sierra Clara"),
    ("wisla", "Marta", "Nowak", "Centrum Ortopedii Wisła"),
    ("mavikiyi", "Emre", "Kaya", "Mavi Kıyı Orthopaedic Hospital"),
    ("nordicjoint", "Erik", "Lund", "Nordic Joint Clinic"),
]

# Patient / referrer accounts: (email, first name, last name).
PATIENT_LOGINS = [
    ("amelia@example.org", "Amelia", "Hughes"),
    ("sam@example.org", "Sam", "Okafor"),
    ("oliver@example.org", "Oliver", "Grant"),
]

STAFF_PERMISSIONS = [
    "view_provider", "change_provider",
    "view_accreditation", "add_accreditation", "change_accreditation",
    "view_capacityoffer", "add_capacityoffer", "change_capacityoffer",
    "view_enquiry", "change_enquiry",
    "view_enquiryevent",
]


class Command(BaseCommand):
    help = "Reset and load the synthetic MedSpan demo data."

    @transaction.atomic
    def handle(self, *args, **options):
        today = timezone.localdate()

        def days(n):
            return today + timedelta(days=n)

        Enquiry.objects.all().delete()
        CareNeed.objects.all().delete()
        CapacityOffer.objects.all().delete()
        Provider.objects.all().delete()
        Procedure.objects.all().delete()

        knee = Procedure.objects.create(
            code="knee-total-arthroplasty",
            name="Total knee replacement",
            specialty="Orthopaedics",
            synonyms="TKA, total knee arthroplasty, knee replacement",
            clinical_notes="Providers usually need recent X-rays, BMI, medication list and "
            "an anaesthetic fitness assessment before accepting a patient.",
        )
        hip = Procedure.objects.create(
            code="hip-total-arthroplasty",
            name="Total hip replacement",
            specialty="Orthopaedics",
            synonyms="THA, total hip arthroplasty, hip replacement",
        )

        def provider(accreditations, **fields):
            p = Provider.objects.create(**fields)
            for acc in accreditations:
                Accreditation.objects.create(provider=p, **acc)
            return p

        V, S, E = (Accreditation.Status.VERIFIED, Accreditation.Status.SELF_REPORTED,
                   Accreditation.Status.EXPIRED)

        provider_a = provider(
            [
                {"body": "JCI hospital accreditation", "status": V, "valid_until": days(620),
                 "verified_at": days(-20), "evidence_note": "Certificate checked against registry"},
                {"body": "Portuguese hospital licence", "status": V, "valid_until": None,
                 "verified_at": days(-20)},
            ],
            name="Clínica Atlântica", short_label="Provider A", country="PT", city="Porto",
            latitude=41.15, longitude=-8.61, languages=["pt", "en", "es"], international_desk=True,
            contact_email="international@atlantica.example", is_pilot_partner=True,
            profile_verified_at=days(-20),
            description="Private orthopaedic hospital with a dedicated international patient desk.",
        )
        rheinhoehe = provider(
            [
                {"body": "EndoCert arthroplasty centre", "status": V, "valid_until": days(400),
                 "verified_at": days(-40)},
                {"body": "ISO 9001", "status": V, "valid_until": days(200), "verified_at": days(-40)},
            ],
            name="Klinikum Rheinhöhe", country="DE", city="Cologne", latitude=50.94, longitude=6.96,
            languages=["de", "en"], international_desk=True, contact_email="intl@rheinhoehe.example",
            profile_verified_at=days(-40), is_pilot_partner=True,
            description="University-affiliated hospital; complex and revision cases.",
        )
        sierra = provider(
            [{"body": "JCI hospital accreditation", "status": S, "valid_until": days(300)}],
            name="Hospital Sierra Clara", country="ES", city="Valencia", latitude=39.47, longitude=-0.38,
            languages=["es", "en", "fr"], international_desk=None,
            contact_email="pacientes@sierraclara.example", profile_verified_at=days(-250),
        )
        wisla = provider(
            [
                {"body": "CMJ national hospital accreditation", "status": V, "valid_until": days(500),
                 "verified_at": days(-15)},
                {"body": "JCI hospital accreditation", "status": E, "valid_until": days(-90)},
            ],
            name="Centrum Ortopedii Wisła", country="PL", city="Kraków", latitude=50.06,
            longitude=19.94, languages=["pl", "en", "de"], international_desk=True,
            contact_email="international@wisla-ortho.example", profile_verified_at=days(-15),
        )
        mavi = provider(
            [{"body": "JCI hospital accreditation", "status": S, "valid_until": None}],
            name="Mavi Kıyı Orthopaedic Hospital", country="TR", city="Izmir", latitude=38.42,
            longitude=27.14, languages=None, international_desk=None,
            contact_email="info@mavikiyi.example", profile_verified_at=None,
        )
        nordic = provider(
            [{"body": "ISO 9001", "status": V, "valid_until": days(150), "verified_at": days(-30)}],
            name="Nordic Joint Clinic", country="SE", city="Gothenburg", latitude=57.71,
            longitude=11.97, languages=["sv", "no", "en"], international_desk=False,
            contact_email="kontakt@nordicjoint.example", profile_verified_at=days(-30),
        )

        offer = CapacityOffer.objects.create
        offer(provider=provider_a, procedure=knee, slots_available=6, earliest_date=days(21),
              availability_updated_at=days(-3), price_min=9500, price_max=12500, currency="EUR",
              price_includes="Surgery, implant, 4 nights, first physiotherapy sessions",
              typical_stay_nights=4,
              capabilities={"revision_surgery": True, "high_bmi": True, "anticoagulated": True,
                            "cardiac_comorbidity": False, "bilateral": True, "robotic_assisted": False})
        offer(provider=provider_a, procedure=hip, slots_available=4, earliest_date=days(28),
              availability_updated_at=days(-3), price_min=10500, price_max=13500, currency="EUR",
              typical_stay_nights=4, capabilities={"revision_surgery": True, "high_bmi": True})
        offer(provider=rheinhoehe, procedure=knee, slots_available=3, earliest_date=days(45),
              availability_updated_at=days(-8), price_min=14000, price_max=18000, currency="EUR",
              price_includes="Surgery, implant, 6 nights", typical_stay_nights=6,
              capabilities={"revision_surgery": True, "high_bmi": True, "anticoagulated": True,
                            "cardiac_comorbidity": True, "bilateral": True, "robotic_assisted": True})
        offer(provider=rheinhoehe, procedure=hip, slots_available=2, earliest_date=days(50),
              availability_updated_at=days(-8), price_min=19000, price_max=15000, currency="EUR",
              notes="Price range entered inconsistently (demo of a data conflict).")
        offer(provider=sierra, procedure=knee, slots_available=4, earliest_date=days(30),
              availability_updated_at=days(-52), price_min=8000, price_max=10500, currency="EUR",
              typical_stay_nights=5,
              capabilities={"revision_surgery": True, "high_bmi": False})
        offer(provider=wisla, procedure=knee, slots_available=8, earliest_date=days(14),
              availability_updated_at=days(-1), price_min=26000, price_max=32000, currency="PLN",
              price_includes="Surgery, implant, 5 nights", typical_stay_nights=5,
              capabilities={"revision_surgery": False, "high_bmi": True, "anticoagulated": True,
                            "robotic_assisted": False})
        offer(provider=mavi, procedure=knee, slots_available=None, earliest_date=days(-10),
              availability_updated_at=days(-70), price_min=None, price_max=None, currency="EUR",
              capabilities={})
        offer(provider=nordic, procedure=knee, slots_available=0, earliest_date=days(120),
              availability_updated_at=days(-5), price_min=15000, price_max=19000, currency="EUR",
              capabilities={"revision_surgery": True, "robotic_assisted": True})

        self._users()

        self._demand(knee, days)

        self.stdout.write(self.style.SUCCESS(
            f"Loaded {Provider.objects.count()} providers, {CapacityOffer.objects.count()} offers.\n"
        ))

    def _users(self):
        username = ADMIN_USERNAME
        admin, _ = User.objects.get_or_create(username=username, defaults={"email": "admin@medspan.example"})
        admin.is_staff = admin.is_superuser = True
        admin.first_name, admin.last_name = "MedSpan", "Operations"
        admin.set_unusable_password()
        admin.save()

        group, _ = Group.objects.get_or_create(name="Provider staff")
        group.permissions.set(Permission.objects.filter(
            content_type__app_label="core", codename__in=STAFF_PERMISSIONS))

        for username, first, last, provider_name in PROVIDER_LOGINS:
            staff, _ = User.objects.get_or_create(username=username)
            staff.is_staff, staff.is_superuser = True, False
            staff.first_name, staff.last_name = first, last
            staff.set_unusable_password()
            staff.save()
            staff.groups.set([group])
            ProviderStaff.objects.update_or_create(
                user=staff, defaults={"provider": Provider.objects.get(name=provider_name)}
            )

    def _demand(self, knee, days):
        """Requests in every state, with backdated activity, so portals and dashboards have a story."""
        now = timezone.now()
        patients = {}
        for email, first, last in PATIENT_LOGINS:
            user, _ = User.objects.get_or_create(username=email)
            user.email, user.first_name, user.last_name = email, first, last
            user.is_staff = user.is_superuser = False
            user.set_unusable_password()
            user.save()
            patients[first] = user

        def offer_of(name):
            return CapacityOffer.objects.get(provider__name=name, procedure=knee)

        def request(patient, need, provider_name, message, timeline, contact_name=None, seen_hours_ago=0):
            """timeline: [(hours_ago, actor, action, new_status, reply)] in time order."""
            offer = offer_of(provider_name)
            result = services.evaluate_one(need, offer)
            sent_at = now - timedelta(hours=timeline[0][0])
            enquiry = Enquiry.objects.create(
                patient=patient, care_need=need, offer=offer, consent_to_share=True,
                contact_name=contact_name or patient.get_full_name(), contact_email=patient.email,
                message=message, match_snapshot=result.to_snapshot(),
            )
            last_provider = None
            for hours_ago, actor, action, status, reply in timeline:
                at = now - timedelta(hours=hours_ago)
                ev = EnquiryEvent.objects.create(enquiry=enquiry, actor=actor, action=action)
                EnquiryEvent.objects.filter(pk=ev.pk).update(at=at)
                if status:
                    enquiry.status = status
                if reply:
                    enquiry.provider_reply = reply
                if actor != enquiry.contact_name:
                    last_provider = at
            enquiry.save()
            Enquiry.objects.filter(pk=enquiry.pk).update(
                created_at=sent_at, provider_updated_at=last_provider,
                patient_seen_at=now - timedelta(hours=seen_hours_ago),
            )
            return enquiry

        S = Enquiry.Status
        amelia, sam, oliver = patients["Amelia"], patients["Sam"], patients["Oliver"]
        amelia_need = CareNeed.objects.create(
            procedure=knee, home_country="GB", languages=["en"], available_from=days(7),
            needed_by=days(90), budget_eur=13000, required_capabilities=["anticoagulated"],
        )
        request(amelia, amelia_need, "Clínica Atlântica",
                "I take apixaban for atrial fibrillation. Could I be considered, and what would you need from me?",
                [(76, "Amelia Hughes", "Sent information request to Clínica Atlântica", None, ""),
                 (74, "Ana Ribeiro", "Opened the enquiry", S.VIEWED, ""),
                 (20, "Ana Ribeiro", "Status changed to “Remote assessment offered”", S.ASSESSMENT_OFFERED,
                  "Thank you, Amelia. Patients on apixaban are fine with our standard bridging protocol. "
                  "We can offer a video assessment with Dr Costa next Tuesday. Please have recent knee X-rays "
                  "and a medication list ready; we will send a secure upload link.")],
                seen_hours_ago=30)
        request(amelia, amelia_need, "Klinikum Rheinhöhe",
                "Comparing options for a knee replacement. Is a stay of 6 nights required?",
                [(72, "Amelia Hughes", "Sent information request to Klinikum Rheinhöhe", None, ""),
                 (50, "Jonas Weber", "Opened the enquiry", S.VIEWED, ""),
                 (46, "Jonas Weber", "Status changed to “Provider needs more information”", S.INFO_REQUESTED,
                  "Guten Tag. Six nights is our usual stay for international patients. Before we can say more, "
                  "could you tell us your BMI and whether you have had previous knee surgery?")],
                seen_hours_ago=40)
        request(amelia, amelia_need, "Centrum Ortopedii Wisła",
                "Is the price inclusive of physiotherapy after discharge?",
                [(5, "Amelia Hughes", "Sent information request to Centrum Ortopedii Wisła", None, "")],
                seen_hours_ago=5)

        referral = CareNeed.objects.create(
            procedure=knee, home_country="GB", submitted_by=CareNeed.SubmittedBy.REFERRER,
            languages=["en"], available_from=days(7), needed_by=days(90), budget_eur=13000,
            required_capabilities=["anticoagulated"], max_travel_km=2500,
        )
        request(sam, referral, "Clínica Atlântica",
                "Referring a 67-year-old patient on apixaban. Could you advise what you need for an initial assessment?",
                [(52, "Sam Okafor (care coordinator)", "Sent information request to Clínica Atlântica", None, "")],
                contact_name="Sam Okafor (care coordinator)", seen_hours_ago=52)

        oliver_need = CareNeed.objects.create(
            procedure=knee, home_country="IE", languages=["en"], available_from=days(14), budget_eur=11000,
        )
        request(oliver, oliver_need, "Clínica Atlântica",
                "Hello, I am 58 and otherwise healthy. How long is the typical recovery before flying home?",
                [(26, "Oliver Grant", "Sent information request to Clínica Atlântica", None, ""),
                 (20, "Ana Ribeiro", "Opened the enquiry", S.VIEWED, "")],
                seen_hours_ago=22)
        request(oliver, oliver_need, "Hospital Sierra Clara",
                "Do you accept patients with a BMI of 41?",
                [(120, "Oliver Grant", "Sent information request to Hospital Sierra Clara", None, ""),
                 (100, "Lucía Moreno", "Opened the enquiry", S.VIEWED, ""),
                 (98, "Lucía Moreno", "Status changed to “Provider declined”", S.DECLINED,
                  "We are sorry: for patients with a BMI over 40 we require an in-person anaesthetic review "
                  "that we cannot offer to international patients at the moment.")],
                seen_hours_ago=90)
