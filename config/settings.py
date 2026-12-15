import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):  # set by Render
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "accounts",
    "wallet",
    "consultations",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]
if not DEBUG:
    # runserver serves static files in development; WhiteNoise does it behind gunicorn.
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")  # the host's proxy ends TLS

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "web" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

# SQLite for local development; set POSTGRES_DB (and friends) to run on PostgreSQL.
if os.environ.get("POSTGRES_DB"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["POSTGRES_DB"],
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }
else:
    # IMMEDIATE: a transaction takes SQLite's write lock when it begins, so concurrent requests
    # wait their turn instead of failing with "database is locked" when they upgrade the lock.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {"transaction_mode": "IMMEDIATE"},
        }
    }

AUTH_USER_MODEL = "accounts.User"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "web" / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
}

# Length of one billable minute in seconds. Keep 60 in production; set it lower
# (e.g. 10) to watch a whole session play out in the demo UI.
BILLING_MINUTE_SECONDS = int(os.environ.get("BILLING_MINUTE_SECONDS", "60"))

# A session can only start if the wallet covers this many minutes at the session's rate.
MIN_START_MINUTES = 5

# Shared secret the (mock) payment gateway sends with recharge callbacks.
RECHARGE_WEBHOOK_SECRET = os.environ.get("RECHARGE_WEBHOOK_SECRET", "dev-webhook-secret")

# The demo page plays the payment gateway, so it needs the webhook secret in the browser.
# With this on, anyone who opens the page can credit a wallet. Only for demos with play money.
DEMO_MODE = os.environ.get("DEMO_MODE", "1" if DEBUG else "0") == "1"

if not DEBUG and (SECRET_KEY == "dev-only-insecure-key" or RECHARGE_WEBHOOK_SECRET == "dev-webhook-secret"):
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY and RECHARGE_WEBHOOK_SECRET when DJANGO_DEBUG=0.")

if "test" in sys.argv:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast, tests only
    BILLING_MINUTE_SECONDS = 60  # the tests count real minutes, whatever the shell has set
