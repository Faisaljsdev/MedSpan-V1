"""Small controlled vocabularies used across the prototype.

Keeping these as code (not free text) is what makes matching possible:
"TKA", "knee replacement" and "total knee arthroplasty" all map to one
procedure code, and capabilities are a fixed list providers declare against.
"""

# ISO 3166 alpha-2 -> (name, approximate population-centre lat, lon).
# Used only to estimate travel distance from a patient's home country.
COUNTRIES = {
    "DE": ("Germany", 51.0, 10.0),
    "ES": ("Spain", 40.2, -3.7),
    "FR": ("France", 46.6, 2.4),
    "GB": ("United Kingdom", 52.5, -1.5),
    "IE": ("Ireland", 53.3, -7.7),
    "IT": ("Italy", 42.8, 12.5),
    "NL": ("Netherlands", 52.2, 5.3),
    "NO": ("Norway", 60.5, 8.5),
    "PL": ("Poland", 52.0, 19.4),
    "PT": ("Portugal", 39.6, -8.0),
    "SE": ("Sweden", 59.5, 15.5),
    "TR": ("Turkey", 39.0, 32.8),
}
COUNTRY_CHOICES = sorted(((code, v[0]) for code, v in COUNTRIES.items()), key=lambda c: c[1])

LANGUAGES = {
    "en": "English",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "sv": "Swedish",
    "tr": "Turkish",
}
LANGUAGE_CHOICES = sorted(LANGUAGES.items(), key=lambda c: c[1])

# Clinical capabilities a provider declares per offer. A patient's need can
# require some of them; an undeclared capability is "unknown", never "yes".
CAPABILITIES = {
    "revision_surgery": "Revision of a previous joint replacement",
    "high_bmi": "Patients with BMI over 40",
    "anticoagulated": "Patients on blood thinners",
    "cardiac_comorbidity": "Patients with cardiac comorbidity (ICU on site)",
    "bilateral": "Both knees in one stay",
    "robotic_assisted": "Robotic-assisted surgery",
}
CAPABILITY_CHOICES = list(CAPABILITIES.items())

# Fixed demo exchange rates to EUR. A real system would use a rates feed and
# show the conversion date next to every converted price.
EUR_RATES = {"EUR": 1.0, "PLN": 0.23, "TRY": 0.027, "GBP": 1.17}


def country_name(code):
    return COUNTRIES.get(code, (code,))[0]


def language_names(codes):
    values = list(codes) if isinstance(codes, tuple) else codes
    return [LANGUAGES[c] for c in values] if valid_languages(values) else []


def valid_languages(value):
    return isinstance(value, list) and all(
        isinstance(code, str) and code in LANGUAGES for code in value
    )


def valid_capabilities(value):
    return isinstance(value, dict) and all(
        code in CAPABILITIES and isinstance(confirmed, bool)
        for code, confirmed in value.items()
    )
