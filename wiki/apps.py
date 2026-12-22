from django.apps import AppConfig
from django.core.checks import Warning, register

ESTNLTK_FUNCTIONS = [
    "estnltk_esc", 
    "estnltk_mark", 
    "estnltk_headline"
]
VKJUKJ_FUNCTIONS = [
    "wiki_search_index", 
    "wiki_year", 
    "wiki_hist_date", 
    "wiki_ukj"
]

class WikiConfig(AppConfig):
    name = 'wiki'

    def ready(self):
        from .sql_loader import function_exists

        @register("database", deploy=True)
        def check_estnltk_functions(app_configs, **kwargs):
            errors = []
            for fn in (
                *ESTNLTK_FUNCTIONS, 
                *VKJUKJ_FUNCTIONS
            ):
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