"""
Django settings for kroonika project.

"""
from pathlib import Path
from zoneinfo import ZoneInfo

import configparser

# Starting with 3.2 new projects are generated with DEFAULT_AUTO_FIELD set to BigAutoField
# To avoid unwanted migrations in the future, either explicitly set DEFAULT_AUTO_FIELD to AutoField
DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'

# Selleks et ei tekiks admin salvestamisel suurte objectide Bad Request 400 viga:
DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000

PROJECT_DIR = Path(__file__).resolve().parent

# Access configparser to load variable values
config = configparser.ConfigParser(allow_no_value=True)
config.read('%s/settings.ini' % (PROJECT_DIR))

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = PROJECT_DIR.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = config['django']['SECRET_KEY']

DEBUG = config['django'].getboolean('DEBUG', fallback=False)

# DEV, TEST or Live server
SERVER_TYPE = config['django'].get('SERVER_TYPE', '')

ALLOWED_HOSTS = [
    'valgalinn.ee', 'www.valgalinn.ee',
    '63.33.55.93', # t4g.small
    '127.0.0.1', 'localhost',
    'testserver',
]

INTERNAL_IPS = [
    "127.0.0.1",
]

ADMINS = [
    ('Kalev', config['superuser']['ADMINEMAIL']),
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.postgres', # Trigram similarity support
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.sitemaps',
    'django_filters', # Laiendatud filtrite jaoks
    'widget_tweaks', # Lisavidinad sisestusvormidele
    'rest_framework', # API liidese jaoks
    'django_recaptcha', # Robot vs inimene sisestuse kontroll
    'crispy_forms', # Vormide kujundamiseks
    'crispy_bootstrap4', # crispy template pack https://github.com/django-crispy-forms/crispy-bootstrap4
    'markdownx', # MarkDown teksti kasutamiseks
    'ajax_select', # ajax selectväljad https://github.com/crucialfelix/django-ajax-selects
    'corsheaders', # https://github.com/adamchainz/django-cors-headers
    'allauth', # django-allauth
    'allauth.account', # django-allauth
    'allauth.socialaccount', # django-allauth
    'allauth.socialaccount.providers.github', # django-allauth
    'allauth.socialaccount.providers.google', # django-allauth
    # 'allauth.socialaccount.providers.facebook', # django-allauth
    # "debug_toolbar", # https://django-debug-toolbar.readthedocs.io
    'inlineedit', # https://github.com/ptav/django-inlineedit
    'ilm.apps.IlmConfig',
    'blog.apps.BlogConfig',
    'kiri.apps.KiriConfig', # e-kirja saatmiseks valgalinn.ee aadressilt
    'wiki.apps.WikiConfig',
    # 'vgvk', # Valga Gümnaasiumi vilistlaskogu j6ulukaart
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',  # https://github.com/adamchainz/django-cors-headers
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.auth.middleware.PersistentRemoteUserMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django.contrib.sites.middleware.CurrentSiteMiddleware', # site info lisamiseks
    'allauth.account.middleware.AccountMiddleware',
    'wiki.middleware.MaintenanceModeMiddleware', # Hooldusrežiimi jaoks
    # "debug_toolbar.middleware.DebugToolbarMiddleware", # https://django-debug-toolbar.readthedocs.io
]

ROOT_URLCONF = 'kroonika.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            BASE_DIR / 'templates',
        ],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'wiki.context_processors.add_vihjevorm', # Tagasiside vormi lisamine kõigile lehtedele
                'wiki.context_processors.get_cookie_consent_inuse', # cookie consent FF oleku lisamine
            ],
        },
    },
]

WSGI_APPLICATION = 'kroonika.wsgi.application'

LOGIN_REDIRECT_URL = 'algus'
LOGOUT_REDIRECT_URL = 'algus'

DATABASES = {
    'default': {
        'ENGINE':   'django.db.backends.postgresql',
        'NAME':     'kroonika_db',
        'USER':     config['postgresql']['PSQL_USER'],
        'PASSWORD': config['postgresql']['PSQL_PSWD'],
        'HOST':     'localhost',
        'PORT':     '5432',
        'CONN_MAX_AGE': 600,
        'TEST': {
            'MIRROR': 'default',
        }
    }
}

CACHES = {
    "default": {
        "BACKEND": config['django'].get(
            'CACHE_BACKEND',
            fallback="django.core.cache.backends.locmem.LocMemCache" # "django.core.cache.backends.redis.RedisCache"
        ),
        "LOCATION": config['django'].get(
            'CACHE_LOCATION',
            fallback="unique-snowflake" # "redis://127.0.0.1:6379"
        ),
    }
}
CACHE_MIDDLEWARE_SECONDS = 600 # The number of seconds each page should be cached

# Password validation
# https://docs.djangoproject.com/en/2.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# django-allauth
AUTHENTICATION_BACKENDS = (
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
)

# settings.ACCOUNT_AUTHENTICATION_METHOD is deprecated, use: settings.ACCOUNT_LOGIN_METHODS = {'email', 'username'}
# ACCOUNT_AUTHENTICATION_METHOD = "username_email"
ACCOUNT_LOGIN_METHODS = {'email', 'username'}

# settings.ACCOUNT_EMAIL_REQUIRED is deprecated, use: settings.ACCOUNT_SIGNUP_FIELDS = ['email*', 'username*', 'password1*', 'password2*']
# ACCOUNT_EMAIL_REQUIRED = True
ACCOUNT_SIGNUP_FIELDS = ['email*', 'username*', 'password1*', 'password2*']

ACCOUNT_EMAIL_VERIFICATION = 'none'
# https://django-allauth.readthedocs.io/en/latest/forms.html
ACCOUNT_FORMS = {
    'add_email': 'allauth.account.forms.AddEmailForm',
    'change_password': 'allauth.account.forms.ChangePasswordForm',
    'disconnect': 'allauth.socialaccount.forms.DisconnectForm',
    'login': 'kroonika.forms.MyCustomLoginForm', # 'allauth.account.forms.LoginForm',
    'reset_password': 'allauth.account.forms.ResetPasswordForm',
    'reset_password_from_key': 'allauth.account.forms.ResetPasswordKeyForm',
    'set_password': 'allauth.account.forms.SetPasswordForm',
    'signup': 'kroonika.forms.MyCustomSignupForm', # 'allauth.account.forms.SignupForm',
    'user_token': 'allauth.account.forms.UserTokenForm',
}

SOCIALACCOUNT_PROVIDERS = {
    'github': {
        'SCOPE': [
            'user',
            'repo',
            'read:org',
        ],
    },
    'google': {
        'SCOPE': [
            'profile',
            'email',
        ],
        'AUTH_PARAMS': {
            'access_type': 'online',
        },
        'OAUTH_PKCE_ENABLED': True,
    },
}

# Internationalization
# https://docs.djangoproject.com/en/2.1/topics/i18n/

LANGUAGE_CODE = 'et'

TIME_ZONE = 'Europe/Tallinn'
EST_TZ = ZoneInfo("Europe/Tallinn")

USE_I18N = True

USE_L10N = True

USE_TZ = True

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/2.1/howto/static-files/
STATICFILES_FINDERS = (
    'django.contrib.staticfiles.finders.FileSystemFinder',
    'django.contrib.staticfiles.finders.AppDirectoriesFinder',
)

STATIC_ROOT = BASE_DIR / 'static/'
STATIC_URL = '/static/'

MEDIA_ROOT = BASE_DIR / 'media/'
MEDIA_URL = '/media/'


DATE_INPUT_FORMATS = [
    '%d.%m.%Y',
    '%d.%m.%y',
    ]

from django_filters.conf import DEFAULTS
def FILTERS_VERBOSE_LOOKUPS() -> dict:
    """
    Settings of django-filters and their default values. Used to localize filter lookups.

    Information about settings:
    https://django-filter.readthedocs.io/en/stable/ref/settings.html#verbose-lookups
    """
    verbose_lookups = DEFAULTS['VERBOSE_LOOKUPS'].copy()
    verbose_lookups.update({
        'icontains': 'sisaldab',
        'contains': 'sisaldab',
    })
    return verbose_lookups

# Settings for django-rest-framework
# https://www.django-rest-framework.org/api-guide/settings/
REST_FRAMEWORK = {
    # Use Django's standard `django.contrib.auth` permissions,
    # or allow read-only access for unauthenticated users.
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.DjangoModelPermissionsOrAnonReadOnly',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_SCHEMA_CLASS': 'rest_framework.schemas.coreapi.AutoSchema'
}

# https://www.google.com/recaptcha/intro/v3.html
SILENCED_SYSTEM_CHECKS = ['django_recaptcha.recaptcha_test_key_error']
GOOGLE_RECAPTCHA_SECRET_KEY = config['recaptcha']['GOOGLE_RECAPTCHA_SECRET_KEY']
GOOGLE_RECAPTCHA_PUBLIC_KEY = config['recaptcha']['GOOGLE_RECAPTCHA_PUBLIC_KEY']

# Markdown settings https://python-markdown.github.io/extensions/index.html
MARKDOWNX_MARKDOWN_EXTENSIONS = [
    'wiki.markdown_custom_processors',
    'markdown.extensions.extra',
    'markdown.extensions.footnotes',
    'markdown.extensions.nl2br',
    'markdown.extensions.sane_lists'
]
MARKDOWNX_MARKDOWN_EXTENSION_CONFIGS = {
    'markdown.extensions.footnotes': {
        'BACKLINK_TITLE': 'Hüppa tekstis tagasi viitele %d'
    }
}
MARKDOWNX_SERVER_CALL_LATENCY = 1000 # kujundatud teksti värskendamise viivitus (ms)

# Kroonika üldised seaded
KROONIKA = {
    'TITLE': 'Valga linna kroonika',
    'DESCRIPTION':
        """
        Valga linna kroonika. Lood Valga linna ajaloost seotuna isikute, asutiste ja kohtadega. 
        """.strip(),
    'ADMINEMAIL': config['superuser']['ADMINEMAIL'],
    'KEYWORDS': ['Valga', 'linn', 'Valga linn', 'kroonika', 'ajalugu'],
    'CALENDAR_SYSTEM_DEFAULT': 'ukj',
    'VIGA_TEKSTIS':'[?]', # Märgib kirjelduses vigase või kontrollimist vajavat kohta
    'PATTERN_OBJECTS': r'\[([\wÀ-ÿ\s\"\-\,\.\(\)]+)\]\(\[(artikkel|isik|organisatsioon|objekt)_([0-9]*)\]\)',
    'PATTERN_PILT': r'\[pilt_([0-9]*)\]',
    'PATTERN_VIIDE': r'\[viide_([0-9]*)\]',
    'KROONIKA_POSTGRESQL_DB_FUNCTIONS': { # PostgreSQL andmebaasi funktsioonid (SQL)
        'ESTNLTK_FUNCTIONS': [
            "estnltk_esc", 
            "estnltk_mark", 
            "estnltk_headline"
        ],
        'VKJUKJ_FUNCTIONS': [
            "wiki_search_index", 
            "wiki_year", 
            "wiki_hist_date", 
            "wiki_ukj"
        ],
        # 'REGEX_SEARCH': [
        #     "wiki_regex_valid",
        #     "wiki_regex_empty",
        #     "wiki_html_escape",
        #     "wiki_haystack",
        #     "wiki_mark",
        #     "wiki_regex_count",
        #     "wiki_headline",
        #     "wiki_headline_rank"
        # ]
    },
    'PREDECESSOR_DESCENDANT_NAMES': { # Objecti eellased välja labelid
        'Artikkel': {
            'predecessor_name': 'Eelnenud lugu',
            'predecessor_name_plural': 'Eelnenud lood',
            'descendant_name': 'Järgnev lugu',
            'descendant_name_plural': 'Järgnevad lood'
        },
        'Isik': {
            'predecessor_name': 'Vanem',
            'predecessor_name_plural': 'Vanemad',
            'descendant_name': 'Laps',
            'descendant_name_plural': 'Lapsed'
        },
        'Organisatsioon': {
            'predecessor_name': 'Eelkäija',
            'predecessor_name_plural': 'Eelkäijad',
            'descendant_name': 'Järeltulija',
            'descendant_name_plural': 'Järeltulijad'
        },
        'Objekt': {
            'predecessor_name': 'Eelkäija',
            'predecessor_name_plural': 'Eelkäijad',
            'descendant_name': 'Järeltulija',
            'descendant_name_plural': 'Järeltulijad'
        },
    }
}

# sites framework: django.contrib.sites
# django-allauth
SITE_ID = 1

# Otsingutes kasutamiseks
TRANSLATION = {
    'w': '[vw]',
    'v': '[vw]',
    'y': '[yiī]',
    'ī': '[yiī]',
    'i': '[yiī]',
    's': '[sšzžß]',
    'š': '[sšzžß]',
    'z': '[sšzžß]',
    'ž': '[sšzžß]',
    'ß': '[sšzžß]',
    'ā': '[aā]',
    'a': '[aā]',
    'ņ': '[nņ]',
    'n': '[nņ]',
    'k': '[ck]',
    'c': '[ck]'
}

# Kasutamiseks genereeritud piltidel
DEFAULT_FONT = "wiki/css/fonts/Raleway/Raleway-Regular.ttf"

# AWS SES credentials
EMAIL_HOST = config['aws_mail']['HOST']
EMAIL_HOST_PASSWORD = config['aws_mail']['PASSWORD_SMTP']
EMAIL_HOST_USER = config['aws_mail']['USERNAME_SMTP']
EMAIL_PORT = config['aws_mail']['PORT']
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = config['aws_mail']['DEFAULT_FROM_EMAIL']

# https://github.com/adamchainz/django-cors-headers
CORS_ALLOW_ALL_ORIGINS = True # Lubatakse k6ik
CORS_URLS_REGEX = r"^/api/.*$"
CSRF_TRUSTED_ORIGINS = [
    'https://valgalinn.ee',
]

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# algus cache in use?
TMP_ALGUSKUVA_CACHE = True

# cookie consent in use?
COOKIE_CONSENT_INUSE = False

# leafleti jaoks
DEFAULT_CENTER = (57.7769268, 26.0308911) # {'lon': 26.0308911, 'lat': 57.7769268} # Jaani kiriku koordinaadid
DEFAULT_MAP_AASTA = '2026' # objektide vaates kaardi vaikimise kiht
DEFAULT_BIGMAP_AASTA = '1683' # suures kaardivaates vaikimisi kiht
DEFAULT_MAP_ZOOM_START = 17
DEFAULT_MIN_ZOOM = 13

FUCHSIA = '#FF00FF'
OBJEKT_COLOR = '#2b5797'
GONE_COLOR = '#FF0000'

GEOJSON_STYLE = {
    'H': {'fill': FUCHSIA, 'color': FUCHSIA, 'weight': 3}, # hoonestus (default)
    'A': {'fill': None, 'color': FUCHSIA, 'weight': 3, 'dashArray': '2, 5'}, # ala (default)
    'M': {'fill': None, 'color': FUCHSIA, 'weight': 3}, # muu (default)
    'HH': {'fill': 'red', 'color': 'red', 'weight': 3, 'dashArray': '2, 5'}, # hoonestus (puudub kaasajal)
    'AH': {'fill': None, 'color': 'red', 'weight': 3, 'dashArray': '2, 5'}, # ala (puudub kaasajal)
    'MH': {'fill': None, 'color': 'red', 'weight': 3, 'dashArray': '2, 5'}, # muu (puudub kaasajal)
    'HE': {'fill': OBJEKT_COLOR, 'color': OBJEKT_COLOR, 'weight': 3}, # hoonestus (olemas kaasajal)
    'AE': {'fill': None, 'color': OBJEKT_COLOR, 'weight': 3, 'dashArray': '2, 5'}, # ala (olemas kaasajal)
    'ME': {'fill': None, 'color': OBJEKT_COLOR, 'weight': 3}, # muu (olemas kaasajal),
    'HV': {'fill': FUCHSIA, 'color': FUCHSIA, 'weight': 2, 'dashArray': '2, 5'},  # hoonestus (virtual)
    'AV': {'fill': None, 'color': FUCHSIA, 'weight': 2, 'dashArray': '2, 5'},  # ala (virtual)
    'MV': {'fill': None, 'color': FUCHSIA, 'weight': 2, 'dashArray': '2, 5'},  # muu (virtual)
}

# https://python-visualization.github.io/folium/modules.html#module-folium.map
LEAFLET_DEFAULT_CSS = [
    ("leaflet_css", "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css"),
    ('bootstrap_css', 'https://maxcdn.bootstrapcdn.com/bootstrap/3.3.6/css/bootstrap.min.css'),
    ('bootstrap_theme_css', 'https://maxcdn.bootstrapcdn.com/bootstrap/3.3.6/css/bootstrap-theme.min.css'),
    ('awesome_markers_font_css', 'https://maxcdn.bootstrapcdn.com/font-awesome/4.6.3/css/font-awesome.min.css'),
    ('awesome_markers_css', 'https://cdnjs.cloudflare.com/ajax/libs/Leaflet.awesome-markers/2.0.2/leaflet.awesome-markers.css'),
    ('awesome_rotate_css', 'https://cdn.jsdelivr.net/gh/python-visualization/folium/folium/templates/leaflet.awesome.rotate.min.css')
]
LEAFLET_DEFAULT_JS = [
    ("leaflet", "https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js"),
    ('jquery', 'https://code.jquery.com/jquery-1.12.4.min.js'),
    ('bootstrap', 'https://maxcdn.bootstrapcdn.com/bootstrap/3.3.6/js/bootstrap.min.js'),
    ('awesome_markers', 'https://cdnjs.cloudflare.com/ajax/libs/Leaflet.awesome-markers/2.0.2/leaflet.awesome-markers.js')
]

# Indicates the frontend framework django crispy forms use
# https://github.com/django-crispy-forms/crispy-bootstrap4
CRISPY_ALLOWED_TEMPLATE_PACKS = ("bootstrap4",)
CRISPY_TEMPLATE_PACK = "bootstrap4"

# Redis server in use?
REDIS_INUSE = config['redis'].getboolean('REDIS_INUSE', fallback=False)
REDIS_HOST = config['redis'].get('HOST', fallback='localhost')

INLINEEDIT_ADAPTORS = {
    "formatted_markdown": "wiki.adaptors.FormattedMarkdownAdaptor",
}

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            # 'format': '{asctime} {levelname:8s} {name:15s} {message}',
            'format': '%(asctime)s %(levelname)-8s %(module)-10s %(name)-15s %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
            # 'style': '{',
            'style': '%',
        },
    },
    'handlers': {
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': 'logs/kroonika_django.log',
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': 'INFO' if DEBUG else 'WARNING',
            "propagate": False,
        },
        'wiki': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
        },
        'ilm': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
        },
    },
}


# Optional but recommended for modern Django Admin styling
AJAX_SELECT_BOOTSTRAP = True
AJAX_SELECT_INLINES = 'inline'

# Kas on jõuluaeg aktiivne?
J6UL = True

# Maintenance mode in use?
MAINTENANCE_MODE = config['django'].getboolean('MAINTENANCE_MODE', fallback=False)