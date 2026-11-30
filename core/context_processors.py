from .models import Enquiry


def patient_nav(request):
    """Unread-update count for the signed-in patient's header badge."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or user.is_staff:
        return {}
    unread = sum(1 for e in Enquiry.objects.filter(patient=user).only(
        "provider_updated_at", "patient_seen_at") if e.has_unread_update)
    return {"patient_unread": unread}
