# Bulk re-index command (EstNLTK is slow — batch it)
# use: python manage.py reindex_estnltk

from django.core.management.base import BaseCommand
from django.contrib.postgres.search import SearchVector
from django.db import connection

from wiki.models import Artikkel
from wiki.nlp import lemma_map

NLP_CONFIG = "simple"


class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--batch", type=int, default=500)

    def handle(self, *a, **o):
        """uuendame lemmade väljad ja indeksi"""
        qs = Artikkel.objects.order_by("pk").iterator(chunk_size=o["batch"])
        buf = []
        for doc in qs:
            doc.kirjeldus_lemma_map = lemma_map(
                doc.kirjeldus
            )
            doc.kirjeldus_lemmas = " ".join(l[2][0] for l in doc.kirjeldus_lemma_map)
            # doc.kirjeldus_lemmas = lemmatized_text(doc.kirjeldus)
            buf.append(doc)
            if len(buf) >= o["batch"]:
                Artikkel.objects.bulk_update(buf, ["kirjeldus_lemmas", "kirjeldus_lemma_map"])
                buf.clear()
        if buf:
            Artikkel.objects.bulk_update(buf, ["kirjeldus_lemmas", "kirjeldus_lemma_map"])
        Artikkel.objects.all().update(
            search_vector=(
                SearchVector("kirjeldus_lemmas", weight="A", config=NLP_CONFIG)
            )
        )
        self.stdout.write(self.style.SUCCESS("Reindexed."))
