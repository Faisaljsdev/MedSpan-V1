"""Django settings for the MedSpan prototype.

DJANGO_SECRET_KEY is required. Other environment variables:
    DJANGO_SECRET_KEY, DJANGO_DEBUG, DJANGO_ALLOWED_HOSTS, DATABASE_URL
"""

import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from django.templatetags.static import static
from django.urls import reverse

BASE_DIR = Path(__file__).resolve().parent.parent
ON_VERCEL = os.environ.get("VERCEL") == "1" and os.environ.get("VERCEL_ENV") != "development"

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY"
)
if not SECRET_KEY:
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY before starting Django.")
DEBUG = os.environ.get("DJANGO_DEBUG", "0" if ON_VERCEL else "1") == "1"
ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "DJANGO_ALLOWED_HOSTS", "" if ON_VERCEL else "localhost,127.0.0.1"
).split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()
]

if ON_VERCEL:
    if DEBUG:
        raise ImproperlyConfigured("Set DJANGO_DEBUG=0 for Vercel deployments.")
    if not os.environ.get("DJANGO_SECRET_KEY") or len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5:
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a private random value of at least 50 characters.")
    if not os.environ.get("DATABASE_URL"):
        raise ImproperlyConfigured("Set DATABASE_URL to the dedicated demo PostgreSQL database.")
    for variable in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        host = os.environ.get(variable, "").strip()
        if host:
            if host not in ALLOWED_HOSTS:
                ALLOWED_HOSTS.append(host)
            origin = f"https://{host}"
            if origin not in CSRF_TRUSTED_ORIGINS:
                CSRF_TRUSTED_ORIGINS.append(origin)
    if not ALLOWED_HOSTS or any("*" in h or h.startswith(".") or "/" in h for h in ALLOWED_HOSTS):
        raise ImproperlyConfigured("Configure exact deployment domains in DJANGO_ALLOWED_HOSTS or Vercel system variables.")
    if any("*" in o or not o.startswith("https://") for o in CSRF_TRUSTED_ORIGINS):
        raise ImproperlyConfigured("Configure exact HTTPS origins in DJANGO_CSRF_TRUSTED_ORIGINS.")

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "core.context_processors.patient_nav",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# SQLite by default; set DATABASE_URL=postgres://... for Postgres.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}", conn_max_age=600
    )
}
if ON_VERCEL:
    if DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
        raise ImproperlyConfigured("Vercel requires a persistent PostgreSQL database; local SQLite is not supported.")
    # Short-lived functions may connect through a transaction pooler.
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
    DATABASES["default"].setdefault("OPTIONS", {}).setdefault("sslmode", "require")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_AUTOREFRESH = DEBUG  # serve from app folders locally; no collectstatic needed
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Hashed, compressed files in production; plain files locally and in tests (no collectstatic needed).
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
                    else "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "portal"
LOGOUT_REDIRECT_URL = "home"
DEFAULT_FROM_EMAIL = "MedSpan <no-reply@medspan.example>"

MAILERS = {
    "default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"},
}

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = ON_VERCEL or os.environ.get("DJANGO_SSL_REDIRECT", "1") == "1"
    SECURE_HSTS_SECONDS = 3600  # short on purpose while this is a prototype

# --- Unfold admin -----------------------------------------------------------

UNFOLD = {
    "SITE_TITLE": "MedSpan Console",
    "SITE_HEADER": "MedSpan",
    "SITE_SUBHEADER": "Provider & verification console",
    "SITE_URL": "/",
    "SITE_SYMBOL": "medical_services",
    "SITE_FAVICONS": [
        {"rel": "icon", "type": "image/svg+xml", "href": lambda request: static("core/favicon.svg")},
    ],
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": False,
    "ENVIRONMENT": "core.admin.environment_callback",
    "DASHBOARD_CALLBACK": "core.dashboard.dashboard_callback",
    "BORDER_RADIUS": "8px",
    "COLORS": {
        # Clinical teal
        "primary": {
            "50": "oklch(98.4% .014 180.72)",
            "100": "oklch(95.3% .051 180.801)",
            "200": "oklch(91% .096 180.426)",
            "300": "oklch(85.5% .138 181.071)",
            "400": "oklch(77.7% .152 181.912)",
            "500": "oklch(70.4% .14 182.503)",
            "600": "oklch(60% .118 184.704)",
            "700": "oklch(51.1% .096 186.391)",
            "800": "oklch(43.7% .078 188.216)",
            "900": "oklch(38.6% .063 188.416)",
            "950": "oklch(27.7% .046 192.524)",
        },
    },
    "SIDEBAR": {
        "show_search": False,
        "show_all_applications": False,
        "navigation": [
            {
                "title": "Overview",
                "items": [
                    {"title": "Dashboard", "icon": "space_dashboard", "link": lambda request: reverse("admin:index")},
                    {"title": "Patient site", "icon": "open_in_new", "link": "/"},
                ],
            },
            {
                "title": "Demand",
                "items": [
                    {
                        "title": "Enquiries",
                        "icon": "mark_email_unread",
                        "link": lambda request: reverse("admin:core_enquiry_changelist"),
                    },
                    {
                        "title": "Care needs (anonymous)",
                        "icon": "person_search",
                        "link": lambda request: reverse("admin:core_careneed_changelist"),
                        "permission": lambda request: request.user.is_superuser,
                    },
                ],
            },
            {
                "title": "Supply",
                "items": [
                    {
                        "title": "Capacity offers",
                        "icon": "event_available",
                        "link": lambda request: reverse("admin:core_capacityoffer_changelist"),
                    },
                    {
                        "title": "Providers",
                        "icon": "local_hospital",
                        "link": lambda request: reverse("admin:core_provider_changelist"),
                    },
                    {
                        "title": "Procedures",
                        "icon": "healing",
                        "link": lambda request: reverse("admin:core_procedure_changelist"),
                        "permission": lambda request: request.user.is_superuser,
                    },
                ],
            },
            {
                "title": "Access",
                "items": [
                    {
                        "title": "Users",
                        "icon": "badge",
                        "link": lambda request: reverse("admin:auth_user_changelist"),
                        "permission": lambda request: request.user.is_superuser,
                    },
                    {
                        "title": "Provider staff",
                        "icon": "group",
                        "link": lambda request: reverse("admin:core_providerstaff_changelist"),
                        "permission": lambda request: request.user.is_superuser,
                    },
                ],
            },
        ],
    },
}
