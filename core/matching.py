"""Transparent, rule-based matching between a care need and capacity offers.

The engine is deliberately free of Django and database access: it takes plain
dataclasses and returns plain dataclasses, so every rule can be unit tested
and every result can be explained line by line.

Pipeline for each offer:
  1. Hard requirements -> pass / fail / unknown.
       any fail     -> bucket "excluded" (shown with its reason, never hidden)
       any unknown  -> bucket "verify"   (could fit, a human must confirm)
       all pass     -> bucket "potential"
  2. Preferences -> points. Unknown data earns 0 points but still counts
     towards the possible total, so missing information never helps a match.
  3. Data-quality flags -> stale, unverified or conflicting information.

Nothing here is a clinical recommendation: the provider always assesses the
patient before anything is confirmed.
"""

from dataclasses import asdict, dataclass, field
from datetime import date
from math import asin, cos, radians, sin, sqrt

from . import reference

STALE_AVAILABILITY_DAYS = 30
STALE_PROFILE_DAYS = 180
PARTIAL_ACCREDITATION_POINTS = 10

# Budget and language are optional; timing, accreditation and distance are defaults.
WEIGHTS = {
    "budget": 25,
    "language": 20,
    "timing": 20,
    "accreditation": 20,
    "distance": 15,
}

PASS, FAIL, UNKNOWN, PARTIAL = "pass", "fail", "unknown", "partial"
POTENTIAL, VERIFY, EXCLUDED = "potential", "verify", "excluded"
BUCKET_ORDER = {POTENTIAL: 0, VERIFY: 1, EXCLUDED: 2}


# --- Inputs -----------------------------------------------------------------


@dataclass(frozen=True)
class Need:
    procedure_code: str
    home_country: str
    max_travel_km: int | None = None
    budget_eur: int | None = None
    budget_is_hard: bool = False
    languages: tuple[str, ...] = ()
    available_from: date | None = None
    needed_by: date | None = None
    required_capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class AccreditationFact:
    body: str
    status: str  # "verified" | "self_reported" | "expired"
    valid_until: date | None = None


@dataclass(frozen=True)
class OfferFacts:
    offer_id: int
    provider_name: str
    procedure_code: str
    country: str
    latitude: float
    longitude: float
    active: bool = True
    provider_label: str = ""
    languages: tuple[str, ...] | None = None
    capabilities: dict = field(default_factory=dict)
    price_min: int | None = None
    price_max: int | None = None
    currency: str = "EUR"
    slots_available: int | None = None
    earliest_date: date | None = None
    availability_updated_at: date | None = None
    profile_verified_at: date | None = None
    accreditations: tuple[AccreditationFact, ...] = ()


# --- Outputs ----------------------------------------------------------------


@dataclass
class Check:
    criterion: str
    kind: str  # "hard" | "preference"
    outcome: str  # pass | fail | unknown | partial
    detail: str
    points: int = 0
    max_points: int = 0


@dataclass
class Flag:
    severity: str  # "warning" | "conflict" | "info"
    text: str


@dataclass
class MatchResult:
    offer: OfferFacts
    bucket: str
    checks: list[Check]
    flags: list[Flag]
    earned_points: int
    possible_points: int
    distance_km: int

    @property
    def score(self):
        if not self.possible_points:
            return None
        return round(100 * self.earned_points / self.possible_points)

    @property
    def hard_checks(self):
        return [c for c in self.checks if c.kind == "hard"]

    @property
    def preference_checks(self):
        return [c for c in self.checks if c.kind == "preference"]

    @property
    def blocking_reasons(self):
        return [c.detail for c in self.hard_checks if c.outcome == FAIL]

    @property
    def open_questions(self):
        return [c.detail for c in self.hard_checks if c.outcome == UNKNOWN]

    def to_snapshot(self):
        """JSON-safe copy stored with an enquiry, for audit."""
        return {
            "bucket": self.bucket,
            "score": self.score,
            "distance_km": self.distance_km,
            "checks": [asdict(c) for c in self.checks],
            "flags": [asdict(f) for f in self.flags],
        }


# --- Helpers ----------------------------------------------------------------


def distance_km(country_code, lat, lon):
    """Great-circle distance from a country's population centre to a point."""
    _, clat, clon = reference.COUNTRIES[country_code]
    dlat, dlon = radians(lat - clat), radians(lon - clon)
    a = sin(dlat / 2) ** 2 + cos(radians(clat)) * cos(radians(lat)) * sin(dlon / 2) ** 2
    return round(2 * 6371 * asin(sqrt(a)))


def to_eur(amount, currency):
    rate = reference.EUR_RATES.get(currency)
    if amount is None or rate is None:
        return None
    return round(amount * rate)


def _scaled(value, full_at, zero_at):
    """Linear score from 1.0 (value <= full_at) to 0.0 (value >= zero_at)."""
    if value <= full_at:
        return 1.0
    if value >= zero_at:
        return 0.0
    return 1 - (value - full_at) / (zero_at - full_at)


def _fmt_date(d):
    return d.strftime("%-d %b %Y")


# --- Data quality -----------------------------------------------------------


def _clean_facts(offer, today, flags):
    """Detect conflicting values; return (earliest_date, price_min_eur, price_max_eur)
    with conflicting values replaced by None (unknown)."""
    earliest = offer.earliest_date
    if earliest and earliest < today:
        flags.append(Flag("conflict", f"Earliest date ({_fmt_date(earliest)}) is in the past, "
                          "so the availability data is out of date. Treated as unknown."))
        earliest = None

    pmin, pmax = offer.price_min, offer.price_max
    if pmin is not None and pmax is not None and pmin > pmax:
        flags.append(Flag("conflict", "Price range is inconsistent (minimum above maximum). "
                          "Treated as unknown."))
        pmin = pmax = None
    if (pmin is None) != (pmax is None):
        missing = "minimum" if pmin is None else "maximum"
        flags.append(Flag("warning", f"Price {missing} is unknown; only one bound is published."))
    if (pmin is not None or pmax is not None) and offer.currency not in reference.EUR_RATES:
        flags.append(Flag("conflict", f"Price is in an unsupported currency ({offer.currency})."))
        pmin = pmax = None
    elif (pmin is not None or pmax is not None) and offer.currency != "EUR":
        flags.append(Flag("info", f"Price converted from {offer.currency} at a fixed demo rate."))
    return earliest, to_eur(pmin, offer.currency), to_eur(pmax, offer.currency)


def _quality_flags(offer, today, flags):
    if offer.availability_updated_at is None:
        flags.append(Flag("warning", "Availability has never been confirmed by the provider."))
    else:
        age = (today - offer.availability_updated_at).days
        if age > STALE_AVAILABILITY_DAYS:
            flags.append(Flag("warning", f"Availability last confirmed {age} days ago (stale after "
                              f"{STALE_AVAILABILITY_DAYS})."))

    if offer.profile_verified_at is None:
        flags.append(Flag("warning", "Provider profile has not been verified by MedSpan."))
    elif (today - offer.profile_verified_at).days > STALE_PROFILE_DAYS:
        flags.append(Flag("warning", "Provider profile was last verified over "
                          f"{STALE_PROFILE_DAYS} days ago."))

    if not offer.accreditations:
        flags.append(Flag("warning", "No accreditation on file."))
    for acc in offer.accreditations:
        if acc.status == "self_reported":
            flags.append(Flag("warning", f"{acc.body}: self-reported, not yet verified by MedSpan."))
        elif acc.status == "expired":
            flags.append(Flag("warning", f"{acc.body}: expired."))
        elif acc.valid_until and acc.valid_until < today:
            flags.append(Flag("conflict", f"{acc.body}: marked verified but expired on "
                              f"{_fmt_date(acc.valid_until)}."))

    if offer.languages is None or len(offer.languages) == 0:
        flags.append(Flag("info", "Languages spoken are not listed."))


def _current_accreditation_level(offer, today):
    """2 = at least one verified and in date, 1 = self-reported only, 0 = none usable."""
    level = 0
    for acc in offer.accreditations:
        if acc.status == "verified" and (acc.valid_until is None or acc.valid_until >= today):
            return 2
        if acc.status == "self_reported" and (acc.valid_until is None or acc.valid_until >= today):
            level = 1
    return level


# --- Matching ---------------------------------------------------------------


def evaluate(need, offer, today):
    checks, flags = [], []
    earliest, price_min_eur, price_max_eur = _clean_facts(offer, today, flags)
    _quality_flags(offer, today, flags)
    dist = distance_km(need.home_country, offer.latitude, offer.longitude)
    capabilities = offer.capabilities
    if not reference.valid_capabilities(capabilities):
        flags.append(Flag("conflict", "Clinical capabilities have an invalid format. Treated as unknown."))
        capabilities = {}

    # 1. Hard requirements
    if offer.procedure_code != need.procedure_code:
        checks.append(Check("Procedure offered", "hard", FAIL, "Does not offer this procedure."))
    elif not offer.active:
        checks.append(Check("Procedure offered", "hard", FAIL,
                            "The provider has paused this offer."))
    else:
        checks.append(Check("Procedure offered", "hard", PASS, "Offers this procedure."))

    for cap in need.required_capabilities:
        label = reference.CAPABILITIES.get(cap, cap)
        declared = capabilities.get(cap)
        if declared is True:
            checks.append(Check(label, "hard", PASS, f"Declares: {label.lower()}."))
        elif declared is False:
            checks.append(Check(label, "hard", FAIL, f"Does not accept: {label.lower()}."))
        else:
            checks.append(Check(label, "hard", UNKNOWN,
                                f"Not stated whether they accept: {label.lower()}."))

    if offer.slots_available is None:
        checks.append(Check("Open capacity", "hard", UNKNOWN, "Number of open slots is not stated."))
    elif offer.slots_available == 0:
        checks.append(Check("Open capacity", "hard", FAIL, "No open slots in the next 90 days."))
    else:
        checks.append(Check("Open capacity", "hard", PASS,
                            f"{offer.slots_available} open slots in the next 90 days."))

    if need.needed_by:
        if earliest is None:
            checks.append(Check("Treatment by your date", "hard", UNKNOWN,
                                "Earliest date is unknown, so your deadline cannot be checked."))
        elif earliest > need.needed_by:
            checks.append(Check("Treatment by your date", "hard", FAIL,
                                f"Earliest date {_fmt_date(earliest)} is after your deadline "
                                f"{_fmt_date(need.needed_by)}."))
        else:
            checks.append(Check("Treatment by your date", "hard", PASS,
                                f"Earliest date {_fmt_date(earliest)} is before your deadline."))

    if need.max_travel_km:
        if dist > need.max_travel_km:
            checks.append(Check("Travel distance", "hard", FAIL,
                                f"About {dist:,} km away, beyond your limit of "
                                f"{need.max_travel_km:,} km."))
        else:
            checks.append(Check("Travel distance", "hard", PASS,
                                f"About {dist:,} km away, within your limit."))

    if need.budget_eur and need.budget_is_hard:
        if price_min_eur is None:
            if price_max_eur is not None and price_max_eur <= need.budget_eur:
                checks.append(Check("Within budget", "hard", PASS,
                                    f"Published maximum about EUR {price_max_eur:,} is within your limit."))
            else:
                checks.append(Check("Within budget", "hard", UNKNOWN,
                                    "Lowest price is unknown, so your budget limit cannot be checked."))
        elif price_min_eur > need.budget_eur:
            checks.append(Check("Within budget", "hard", FAIL,
                                f"Lowest price about €{price_min_eur:,} is above your limit of "
                                f"€{need.budget_eur:,}."))
        else:
            checks.append(Check("Within budget", "hard", PASS,
                                f"Lowest price about €{price_min_eur:,} is within your limit."))

    # 2. Preferences
    if need.budget_eur:
        w = WEIGHTS["budget"]
        if price_max_eur is not None and price_max_eur <= need.budget_eur:
            detail = (f"Up to EUR {price_max_eur:,}, within your budget; minimum unknown."
                      if price_min_eur is None else
                      f"€{price_min_eur:,}–{price_max_eur:,}, within your budget.")
            checks.append(Check("Price", "preference", PASS,
                                detail, w, w))
        elif price_min_eur is not None and price_min_eur > need.budget_eur:
            checks.append(Check("Price", "preference", FAIL,
                                f"From EUR {price_min_eur:,}, above your budget.", 0, w))
        elif price_min_eur is None or price_max_eur is None:
            checks.append(Check("Price", "preference", UNKNOWN,
                                "Price range is incomplete or unknown; confirm the total with the provider.",
                                0, w))
        else:
            pts = round(w * 0.6)
            checks.append(Check("Price", "preference", PARTIAL,
                                f"€{price_min_eur:,}–{price_max_eur:,}; may exceed your budget.",
                                pts, w))

    if need.languages:
        w = WEIGHTS["language"]
        names = ", ".join(reference.language_names(need.languages))
        if not offer.languages:
            checks.append(Check("Language", "preference", UNKNOWN,
                                "Provider has not listed its languages.", 0, w))
        else:
            shared = [lang for lang in need.languages if lang in offer.languages]
            if shared:
                checks.append(Check("Language", "preference", PASS,
                                    f"Staff speak {', '.join(reference.language_names(shared))}.",
                                    w, w))
            else:
                checks.append(Check("Language", "preference", FAIL,
                                    f"No shared language listed ({names}); an interpreter may be "
                                    "needed.", 0, w))

    w = WEIGHTS["timing"]
    start = max(need.available_from or today, today)
    if earliest is None:
        checks.append(Check("Waiting time", "preference", UNKNOWN, "Earliest date unknown.", 0, w))
    else:
        wait = max((earliest - start).days, 0)
        pts = round(w * _scaled(wait, 30, 120))
        outcome = PASS if pts == w else (FAIL if pts == 0 else PARTIAL)
        detail = ("Available when you are." if wait == 0
                  else f"Earliest date {_fmt_date(earliest)}, about {wait} days after you are ready.")
        checks.append(Check("Waiting time", "preference", outcome, detail, pts, w))

    w = WEIGHTS["accreditation"]
    level = _current_accreditation_level(offer, today)
    if level == 2:
        checks.append(Check("Accreditation", "preference", PASS,
                            "At least one accreditation verified by MedSpan and in date.", w, w))
    elif level == 1:
        checks.append(Check("Accreditation", "preference", PARTIAL,
                            "Accreditation is self-reported only.", PARTIAL_ACCREDITATION_POINTS, w))
    else:
        checks.append(Check("Accreditation", "preference", UNKNOWN,
                            "No current accreditation on file.", 0, w))

    w = WEIGHTS["distance"]
    pts = round(w * _scaled(dist, 500, need.max_travel_km or 3000))
    outcome = PASS if pts == w else (FAIL if pts == 0 else PARTIAL)
    checks.append(Check("Distance", "preference", outcome,
                        f"About {dist:,} km from {reference.country_name(need.home_country)}.",
                        pts, w))

    hard = [c.outcome for c in checks if c.kind == "hard"]
    bucket = EXCLUDED if FAIL in hard else (VERIFY if UNKNOWN in hard else POTENTIAL)
    prefs = [c for c in checks if c.kind == "preference"]
    return MatchResult(
        offer=offer,
        bucket=bucket,
        checks=checks,
        flags=flags,
        earned_points=sum(c.points for c in prefs),
        possible_points=sum(c.max_points for c in prefs),
        distance_km=dist,
    )


def match(need, offers, today):
    """Evaluate every offer and order: potential, then verify, then excluded;
    best score first within a bucket, then fewer warnings, then nearer."""
    results = [evaluate(need, o, today) for o in offers]
    results.sort(key=lambda r: (BUCKET_ORDER[r.bucket], -(r.score or 0),
                                len(r.flags), r.distance_km))
    return results
