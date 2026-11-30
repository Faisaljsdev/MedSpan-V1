from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods

from . import matching, reference, services
from .forms import CareNeedForm, EnquiryForm, PatientLoginForm, PatientSignUpForm
from .models import CapacityOffer, CareNeed, Enquiry, Provider


def home(request):
    return render(request, "core/home.html", {
        "provider_count": Provider.objects.count(),
        "country_count": Provider.objects.values("country").distinct().count(),
    })


@require_http_methods(["GET", "POST"])
def search(request):
    form = CareNeedForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        care_need = form.save()
        return redirect(care_need)
    return render(request, "core/search.html", {"form": form})


def _need_summary(care_need):
    return {
        "procedure": care_need.procedure.name,
        "home": reference.country_name(care_need.home_country),
        "languages": ", ".join(reference.language_names(care_need.languages)),
        "capabilities": [reference.CAPABILITIES.get(c, c) for c in care_need.required_capabilities],
    }


def results(request, reference_id):
    """Renders a skeleton first; the page then fetches ?partial=1 for the ranked results."""
    care_need = get_object_or_404(CareNeed.objects.select_related("procedure"), reference=reference_id)
    context = {"need": care_need, "summary": _need_summary(care_need)}
    if not request.GET.get("partial"):
        context["candidate_count"] = services.candidate_offers(care_need).count()
        return render(request, "core/results.html", context)

    ranked = services.run_match(care_need)
    buckets = {matching.POTENTIAL: [], matching.VERIFY: [], matching.EXCLUDED: []}
    for result, offer in ranked:
        buckets[result.bucket].append({"r": result, "offer": offer})
    context.update({
        "potential": buckets[matching.POTENTIAL],
        "verify": buckets[matching.VERIFY],
        "excluded": buckets[matching.EXCLUDED],
        "total": len(ranked),
    })
    fragment = request.headers.get("X-Requested-With") == "fetch"
    return render(request, "core/_results_body.html" if fragment else "core/results_full.html", context)


def _is_patient(user):
    return user.is_authenticated and not user.is_staff


@require_http_methods(["GET", "POST"])
def offer_detail(request, reference_id, offer_id):
    care_need = get_object_or_404(CareNeed.objects.select_related("procedure"), reference=reference_id)
    offer = get_object_or_404(
        CapacityOffer.objects.select_related("provider", "procedure")
        .prefetch_related("provider__accreditations"),
        pk=offer_id,
        procedure=care_need.procedure,
    )
    result = services.evaluate_one(care_need, offer)
    can_enquire = result.bucket != matching.EXCLUDED
    patient = request.user if _is_patient(request.user) else None
    form = EnquiryForm(request.POST or None, user=patient)

    if request.method == "POST":
        if not patient:
            return redirect(f"{reverse('login')}?next={request.path}")
        if not can_enquire:
            messages.error(request, "This provider does not meet a must-have requirement.")
        elif form.is_valid():
            enquiry = services.create_enquiry(
                care_need,
                offer,
                result,
                contact_name=form.cleaned_data["contact_name"],
                contact_email=patient.email,
                message=form.cleaned_data["message"],
                consent=form.cleaned_data["consent"],
                patient=patient,
            )
            messages.success(request, f"Your request was sent to {offer.provider.name}.")
            return redirect(enquiry)

    provider = offer.provider
    return render(request, "core/offer_detail.html", {
        "need": care_need,
        "summary": _need_summary(care_need),
        "offer": offer,
        "provider": provider,
        "r": result,
        "form": form,
        "patient": patient,
        "can_enquire": can_enquire,
        "already_sent": patient and Enquiry.objects.filter(
            patient=patient, care_need=care_need, offer=offer).first(),
        "capabilities": [
            {"label": label, "value": offer.capabilities.get(code)
             if reference.valid_capabilities(offer.capabilities) else None}
            for code, label in reference.CAPABILITIES.items()
        ],
        "accreditations": provider.accreditations.all(),
    })


def enquiry_status(request, reference_id):
    enquiry = get_object_or_404(
        Enquiry.objects.select_related("offer__provider", "offer__procedure", "care_need", "patient"),
        reference=reference_id,
    )
    if not request.user.is_authenticated:
        return redirect(f"{reverse('login')}?next={request.path}")
    if not request.user.is_superuser and (
        enquiry.patient_id is None or request.user.pk != enquiry.patient_id
    ):
        raise PermissionDenied
    was_unread = enquiry.has_unread_update
    if request.user == enquiry.patient:
        services.mark_seen_by_patient(enquiry)
    return render(request, "core/enquiry_status.html", {
        "enquiry": enquiry,
        "was_unread": was_unread,
        "events": enquiry.events.all(),
        "steps": _status_steps(enquiry),
    })


def _status_steps(enquiry):
    labels = ["Request sent", "Provider viewed it", "Provider replied", "Assessment offered"]
    return [{"label": label, "done": i < enquiry.progress_step} for i, label in enumerate(labels)]


# --- Patient accounts -------------------------------------------------------


def _safe_next(request, default="portal"):
    nxt = request.POST.get("next") or request.GET.get("next")
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return nxt
    return reverse(default)


@require_http_methods(["GET", "POST"])
def signup(request):
    if _is_patient(request.user):
        return redirect("portal")
    form = PatientSignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, f"Welcome, {user.first_name}. Your account is ready.")
        return redirect(_safe_next(request))
    return render(request, "core/auth/signup.html", {"form": form, "next": request.GET.get("next", "")})


class PatientLoginView(LoginView):
    template_name = "core/auth/login.html"
    authentication_form = PatientLoginForm
    redirect_authenticated_user = False


@login_required
def portal(request):
    if request.user.is_staff:
        return redirect("admin:index")
    enquiries = list(
        Enquiry.objects.filter(patient=request.user)
        .select_related("offer__provider", "offer__procedure")
        .prefetch_related("events")
    )
    open_ = [e for e in enquiries if e.is_open]
    return render(request, "core/portal.html", {
        "enquiries": enquiries,
        "stats": {
            "total": len(enquiries),
            "open": len(open_),
            "updates": sum(1 for e in enquiries if e.has_unread_update),
            "replied": sum(1 for e in enquiries if e.provider_reply),
        },
    })
