from django.apps import AppConfig
from django.conf import settings
from django.core.checks import Warning, register

KROONIKA_POSTGRESQL_DB_FUNCTIONS = settings.KROONIKA['KROONIKA_POSTGRESQL_DB_FUNCTIONS']

class WikiConfig(AppConfig):
    name = 'wiki'

    def ready(self):
        from .sql_loader import function_exists

        @register("database", deploy=True)
        def check_estnltk_functions(app_configs, **kwargs):
            errors = []
            fns = []
            for _, item in KROONIKA_POSTGRESQL_DB_FUNCTIONS.items():
                fns.extend(item)
            if len(fns) > 0:
                for fn in fns:
                    try:
                        if not function_exists(fn):
                            errors.append(Warning(
                                f"PostgreSQL function {fn}() is missing.",
                                hint="Run: python manage.py load_sql",
                                id="corpus.W001",
                            ))
                    except Exception:          # DB not reachable during collectstatic etc.
                        pass
                return errors