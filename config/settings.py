import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent
# .env اختياري: يُقرأ من جذر المشروع أولًا ثم من جذر الحل (توافق مع الإعداد المشترك).
load_dotenv(BASE_DIR / '.env')
load_dotenv(PROJECT_ROOT / '.env')


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, '1' if default else '0').lower() in {'1', 'true', 'yes', 'on'}


def env_list(name: str, default: str = '') -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(',') if item.strip()]


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


# مفتاح احتياطي عشوائي لكل عملية عند غياب المتغير — يكفي للتطوير،
# وفي الإنتاج يجب ضبط DJANGO_SECRET_KEY ثابتًا (في .env أو بيئة التشغيل).
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY') or secrets.token_hex(50)

DEBUG = env_bool('DJANGO_DEBUG', True)
ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1')
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')

INSTALLED_APPS = [
    'core.admin_config.MawaredAdminConfig',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'accounts',
    'core',
    'training',
    'workflow',
    'selfservice',
    'sap',
]

MIDDLEWARE = [
    'core.middleware.RequestContextMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.middleware.SecurityHeadersMiddleware',
]
if env_bool('AUDIT_ENABLED', True):
    MIDDLEWARE.insert(-1, 'core.middleware.AuditMiddleware')

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'django.template.context_processors.csrf',
                'core.navigation.navigation',
                'core.context_processors.static_assets',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'mssql',
        'NAME': os.getenv('DB_NAME', 'MawaredPortal'),
        'USER': os.getenv('DB_USER', 'sa'),
        'PASSWORD': os.getenv('DB_PASSWORD', ''),
        'HOST': os.getenv('DB_HOST', '.'),
        'PORT': os.getenv('DB_PORT', ''),
        'OPTIONS': {
            'driver': os.getenv('MSSQL_DRIVER', 'ODBC Driver 17 for SQL Server'),
            'extra_params': os.getenv(
                'MSSQL_EXTRA_PARAMS',
                'Encrypt=no;TrustServerCertificate=yes',
            ),
            'connection_timeout': env_int('DB_CONNECTION_TIMEOUT', 15),
            'query_timeout': env_int('DB_QUERY_TIMEOUT', 60),
        },
        'CONN_MAX_AGE': env_int('DB_CONN_MAX_AGE', 60),
        'ATOMIC_REQUESTS': env_bool('DB_ATOMIC_REQUESTS', True),
    }
}

SAP_ENABLED = env_bool('SAP_ENABLED', True)
SAP_BASE_URL = os.getenv('SAP_BASE_URL', 'http://127.0.0.1:8100')
SAP_SERVICE_PATH = os.getenv('SAP_SERVICE_PATH', '/sap/opu/odata/sap/ZHR_MAWARED_SRV')
SAP_CLIENT = os.getenv('SAP_CLIENT', '100')
SAP_USERNAME = os.getenv('SAP_USERNAME', '')
SAP_PASSWORD = os.getenv('SAP_PASSWORD', '')
SAP_TIMEOUT_SECONDS = env_int('SAP_TIMEOUT_SECONDS', 30)
SAP_VERIFY_TLS = env_bool('SAP_VERIFY_TLS', True)
SAP_CA_BUNDLE = os.getenv('SAP_CA_BUNDLE', '')
SAP_DISPLAY_NAME = os.getenv('SAP_DISPLAY_NAME', 'SAP ERP - HCM')
SAP_RESULTS_ENTITY = os.getenv('SAP_RESULTS_ENTITY', 'TrainingResults')

AUTH_USER_MODEL = 'accounts.User'
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'ar'
TIME_ZONE = 'Africa/Cairo'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': (
            'django.contrib.staticfiles.storage.StaticFilesStorage'
            if DEBUG
            else 'whitenoise.storage.CompressedManifestStaticFilesStorage'
        )
    },
}

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'

SESSION_ENGINE = os.getenv('DJANGO_SESSION_ENGINE', 'django.contrib.sessions.backends.db')
SESSION_COOKIE_NAME = 'mawared_session'
CSRF_COOKIE_NAME = 'mawared_csrf'
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Strict'
CSRF_COOKIE_SAMESITE = 'Strict'
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin'
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o750
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_USE_SESSIONS = True

if env_bool('DJANGO_HTTPS'):
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# لا يُعتمد ترويسة X-Forwarded-For إلا عند التشغيل خلف وكيل عكسي موثوق.
TRUST_X_FORWARDED_FOR = env_bool('TRUST_X_FORWARDED_FOR')

DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 500

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'INFO' if DEBUG else 'WARNING'},
}
