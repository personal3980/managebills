from os import getenv
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
SECRET_KEY = getenv("DJANGO_SECRET_KEY")
DEBUG = getenv("DJANGO_DEBUG") == "1"
ALLOWED_HOSTS = getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
SITE_URL = getenv("SITE_URL", "http://127.0.0.1:8000").rstrip("/")
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SITE_URL.startswith("https://")
SECURE_SSL_REDIRECT = SITE_URL.startswith("https://")
SECURE_HSTS_SECONDS = int(getenv("SECURE_HSTS_SECONDS", "31536000" if SECURE_SSL_REDIRECT else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = getenv("SECURE_HSTS_INCLUDE_SUBDOMAINS") == "1"
SECURE_HSTS_PRELOAD = getenv("SECURE_HSTS_PRELOAD") == "1"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"
MAX_FILE = 5 * 1024 * 1024
SHOW_SAMPLE_FILES = getenv("SHOW_SAMPLE_FILES") == "1"
DATA_UPLOAD_MAX_NUMBER_FILES = 1
FILE_UPLOAD_MAX_MEMORY_SIZE = MAX_FILE + 65536
OPENAI_CHAT_API_KEY = getenv("OPENAI_CHAT_API_KEY", "")
OPENAI_CHAT_MODEL = getenv("OPENAI_CHAT_MODEL", "gpt-6-luna")
OPENAI_TRANSCRIPTION_MODEL = getenv("OPENAI_TRANSCRIPTION_MODEL", "gpt-4o-mini-transcribe")
OPENAI_EMBEDDING_MODEL = getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
CHROMA_PATH = str(BASE_DIR / getenv("CHROMA_PATH", "var/chroma"))
RAZORPAY_KEY_ID = getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = getenv("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = getenv("RAZORPAY_WEBHOOK_SECRET", "")

INSTALLED_APPS = [
    "ledger",
    "config.admin.SecureAdminConfig",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "ledger.security.RequestLimits",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "ledger.security.Protection",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": getenv("MYSQL_DATABASE", "managebills"),
        "USER": getenv("MYSQL_USER", "mb_web"),
        "PASSWORD": getenv("MYSQL_PASSWORD", ""),
        "HOST": getenv("MYSQL_HOST", "127.0.0.1"),
        "PORT": getenv("MYSQL_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.2/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = getenv("TIME_ZONE", "Asia/Kolkata")

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "var/static"

# Default primary key field type
# https://docs.djangoproject.com/en/5.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Enable on one ASGI instance only, with an absolute private backup directory.
BACKUP_DIRECTORY = getenv("BACKUP_DIRECTORY", "")


PRODUCTION = getenv("MB_PRODUCTION") == "1"
# Explicit HTTPS test deployment. Keep the production host, TLS, DB and scanner checks.
PREVIEW = PRODUCTION and getenv("MB_PREVIEW") == "1"
SESSION_COOKIE_AGE = 8 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_IDLE_SECONDS = 1800
ADMIN_IDLE_SECONDS = 900
OTP_TOTP_ISSUER = "ManageBills"
OTP_TOTP_THROTTLE_FACTOR = 1
EMAIL_BACKEND = getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = getenv("EMAIL_HOST", "")
EMAIL_HOST_USER = getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = True
EMAIL_PORT = int(getenv("EMAIL_PORT", "587"))
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = getenv("DEFAULT_FROM_EMAIL", "")
VERIFY_EMAIL = (PRODUCTION and not PREVIEW) or bool(EMAIL_HOST)
BACKUP_KEY = getenv("BACKUP_KEY", "")
GLOBAL_AI_CENTS = int(getenv("GLOBAL_AI_CENTS", "1000"))
DEMO_NETWORK_CENTS = int(getenv("DEMO_NETWORK_CENTS", "100"))
BLOCK_AI = getenv("BLOCK_AI") == "1"
MYSQL_CA = getenv("MYSQL_CA", "")
if MYSQL_CA:
    DATABASES["default"]["OPTIONS"]["ssl"] = {"ca": MYSQL_CA, "check_hostname": True}
    DATABASES["default"]["OPTIONS"]["ssl_mode"] = "VERIFY_IDENTITY"
if getenv("MYSQL_SOCKET"):
    DATABASES["default"]["HOST"] = getenv("MYSQL_SOCKET")
if PRODUCTION:
    origin = urlsplit(SITE_URL)
    if (
        DEBUG
        or origin.scheme != "https"
        or not origin.hostname
        or origin.path
        or origin.hostname not in ALLOWED_HOSTS
        or "*" in ALLOWED_HOSTS
        or not SECURE_HSTS_SECONDS
        or len(SECRET_KEY or "") < 50
        or SHOW_SAMPLE_FILES
    ):
        raise ImproperlyConfigured(
            "Production requires HTTPS, HSTS, a strong secret, exact hosts and no debug or sample files."
        )
    if (
        not MYSQL_CA
        or len(DATABASES["default"]["PASSWORD"]) < 32
        or DATABASES["default"]["USER"] == "root"
    ):
        raise ImproperlyConfigured("Use a dedicated MySQL account, strong password and trusted CA.")
    if VERIFY_EMAIL and (
        not EMAIL_HOST
        or not DEFAULT_FROM_EMAIL
        or EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend"
    ):
        raise ImproperlyConfigured("Production signup requires an SMTP host and sender.")
    if RAZORPAY_KEY_ID or RAZORPAY_KEY_SECRET or RAZORPAY_WEBHOOK_SECRET:
        if PREVIEW:
            if not RAZORPAY_KEY_ID.startswith("rzp_test_") or not RAZORPAY_KEY_SECRET:
                raise ImproperlyConfigured(
                    "Use a Razorpay test key pair or disable preview payments."
                )
        elif (
            not RAZORPAY_KEY_ID.startswith("rzp_live_")
            or not RAZORPAY_KEY_SECRET
            or not RAZORPAY_WEBHOOK_SECRET
        ):
            raise ImproperlyConfigured(
                "Use live Razorpay credentials with a webhook secret, or disable payments."
            )
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"audit": {"class": "logging.StreamHandler"}},
    "loggers": {
        "managebills.security": {"handlers": ["audit"], "level": "INFO", "propagate": False},
        "uvicorn.access": {"handlers": [], "propagate": False},
    },
}
SCANNER_HOST = getenv("SCANNER_HOST", "")
if PRODUCTION and not SCANNER_HOST:
    raise ImproperlyConfigured("Configure the upload scanner in production.")

TURNSTILE_SITE_KEY = getenv("TURNSTILE_SITE_KEY", "").strip()
TURNSTILE_SECRET_KEY = getenv("TURNSTILE_SECRET_KEY", "").strip()
if bool(TURNSTILE_SITE_KEY) != bool(TURNSTILE_SECRET_KEY):
    raise ImproperlyConfigured("Configure both Turnstile keys together.")
if PRODUCTION and (
    (not TURNSTILE_SITE_KEY and not PREVIEW)
    or any(
        key.startswith(("1x000000", "2x000000", "3x000000"))
        for key in (TURNSTILE_SITE_KEY, TURNSTILE_SECRET_KEY)
    )
):
    raise ImproperlyConfigured(
        "Production requires real Cloudflare Turnstile site and secret keys."
    )
