from datetime import datetime
import json
import logging

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Count, Q, F, Value, CharField, ExpressionWrapper, IntegerField
from django.db.models.functions import Concat
from django.utils.safestring import mark_safe

import django_filters
from django_filters import rest_framework as filters

import redis

from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import (
    Kroonika,
    Artikkel,
    Isik,
    Objekt,
    Organisatsioon,
    Pilt,
    Allikas,
    Viide
)
from .serializers import (
    UserSerializer,
    ArtikkelSerializer,
    IsikSerializer,
    ObjektSerializer,
    OrganisatsioonSerializer,
    PiltSerializer,
    AllikasSerializer,
    ViideSerializer,
    KroonikaSerializer
)

from wiki.utils.monitoring import get_aws_log_data, get_aws_restarts_data

TRANSLATION = settings.TRANSLATION

if settings.REDIS_INUSE:
    redis_client = redis.Redis(host=settings.REDIS_HOST, port=6379, db=0)

logger = logging.getLogger(__name__)

class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    permission_classes = (IsAuthenticated,)
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud


class IsikFilter(filters.FilterSet):
    perenimi = django_filters.CharFilter(field_name='perenimi', lookup_expr='icontains')
    eesnimi = django_filters.CharFilter(field_name='eesnimi', lookup_expr='icontains')
    nimi = django_filters.CharFilter(method='filter_nimi')
    sisaldab = django_filters.CharFilter(method='filter_sisaldab')
    erilised = django_filters.CharFilter(method='filter_erilised')

    def get_erilised(
        # self, 
    )-> set:
        """
        Tagastab loendi isikute id-dest, 
        kes on seotud:
        - suure hulga artiklitega, 
        - mitmete organisatsioonidega,
        - Valga linnavalitsusega (org="Valga linnavalitsus"),
        - Valga linnaga (org="Valga linn").
        :param queryset: Isikute queryset
        :return: loend isikute id-dest, kes on seotud artiklite ja organisatsioonidega ning Valga linnavalitsuse ja Valga linnaga
        """
        
        TOP_N = 100  # mitu isikut tagastada
        queryset = Isik.objects.daatumitega()

        # Enim seotud isikud (artiklid + organisatsioonid)
        isikud_top_seotud = queryset.annotate(
            artikkel_count=Count("artikkel", distinct=True), 
            organisatsioon_count=Count("organisatsioonid", distinct=True)
        )
        isikud_top_seotud = isikud_top_seotud.annotate(
            items_total=ExpressionWrapper(
                F("artikkel_count") + 
                F("organisatsioon_count"), 
                output_field=IntegerField()
            )
        ).order_by("-items_total").values_list('id', flat=True)

        # Valga linnavalitsusega seotud isikud
        o = Organisatsioon.objects.filter(nimi="Valga linnavalitsus").first()
        isikud_linnavalitsejad = queryset.filter(organisatsioonid=o).values_list('id', flat=True)

        # Valga linnaga seotud isikud
        o2 = Organisatsioon.objects.filter(nimi="Valga linn").first()
        isikud_seotud_linnaga = queryset.filter(organisatsioonid=o2).values_list('id', flat=True)

        # Ühendame kõik seotud isikud
        isikud_erilised = list(
            set(isikud_top_seotud[:TOP_N]) | 
            set(isikud_linnavalitsejad) | 
            set(isikud_seotud_linnaga)
        )

        if settings.REDIS_INUSE: # salvestame redisesse
            redis_client.set(
                'wiki_isikud_erilised',
                json.dumps(isikud_erilised),
                ex=(24 * 60 * 60)
            )

        return isikud_erilised

    def filter_nimi(self, queryset, field_name, value):
        """
        Otsib fraasi ees- või perenimest
        :param queryset:
        :param field_name:
        :param value:
        :return: queryset
        """
        return queryset.filter(
            Q(eesnimi__icontains=value) | Q(perenimi__icontains=value)
        )

    def filter_sisaldab(self, queryset, field_name, value):
        value = value.translate(str.maketrans(TRANSLATION))
        tags = value.split(' ')
        for tag in tags:
            queryset = queryset.filter(
                Q(eesnimi__iregex=rf'{tag}') |
                Q(perenimi__iregex=rf'{tag}')
            )
        return queryset

    def filter_erilised(self, queryset, field_name, value):
        """
        Otsib isikuid, kelle sünniaeg on antud kuupäevaga seotud
        :param queryset:
        :param field_name:
        :param value: # Kuupäev stringina, nt "1913-12-31"
        :return: queryset
        """
        tags = value.split('-')
        try:
            aasta = int(tags[0])
            kuu = int(tags[1])
            p2ev = int(tags [2])
            _ = datetime(aasta, kuu, p2ev) # kontrollime, et kuupäev on korrektne
        except (ValueError, IndexError):
            return queryset.none()

        if settings.REDIS_INUSE and redis_client.exists('wiki_isikud_erilised'):
            featured_jsondumps = redis_client.get('wiki_isikud_erilised')
            featured = json.loads(featured_jsondumps)
        else:
            featured = self.get_erilised()

        return queryset.filter(
            dob__day=p2ev,
            dob__month=kuu
        ).filter(
            id__in=featured
        ).order_by('hist_year')


class IsikViewSet(viewsets.ModelViewSet):
    """
    retrieve:
    Isiku kirje

    list:
    Isikute loetelu
    """
    queryset = Isik.objects.all()
    serializer_class = IsikSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud
    # Järgnev vajalik, et saaks teha filtreeritud API päringuid
    filter_backends = (filters.DjangoFilterBackend,)
    filterset_class = IsikFilter

    def get_queryset(self):
        return Isik.objects.daatumitega(self.request)

    def get_view_name(self) -> str:
        return "Isikud"

    def get_view_description(self, html=False) -> str:
        text = "Inimesed"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class ObjektFilter(filters.FilterSet):
    nimi = django_filters.CharFilter(field_name='nimi', lookup_expr='icontains')
    sisaldab = django_filters.CharFilter(method='filter_sisaldab')
    erilised = django_filters.CharFilter(method='filter_erilised')
    
    def get_erilised(
        self, 
    )-> list:
        """
        Tagastab loendi objektide id-dest, 
        kes on seotud:
        - suure hulga artiklitega, 
        - mitmete isikutega,
        :param queryset: Objektide queryset
        :return: loend objektide id-dest, kes on seotud artiklite ja isikutega
        """
        
        TOP_N = 50  # mitu objekti tagastada
        queryset = Objekt.objects.daatumitega()
        
        # Enim seotud objektid (artiklid + isikud)
        objektid_top_seotud = queryset.annotate(
            artikkel_count=Count("artikkel", distinct=True), 
            isik_count=Count("isik", distinct=True)
        )
        objektid_top_seotud = objektid_top_seotud.annotate(
            items_total=ExpressionWrapper(
                F("artikkel_count") + 
                F("isik_count"), 
                output_field=IntegerField()
            )
        ).order_by("-items_total").values_list('id', flat=True)

        # Ühendame kõik seotud objektid
        objektid_erilised = list(set(objektid_top_seotud[:TOP_N]))

        if settings.REDIS_INUSE: # salvestame redisesse
            redis_client.set(
                'wiki_objektid_erilised',
                json.dumps(objektid_erilised),
                ex=(24 * 60 * 60)
            )

        return objektid_erilised

    def filter_sisaldab(self, queryset, field_name, value):
        value = value.translate(str.maketrans(TRANSLATION))
        tags = value.split(' ')
        for tag in tags:
            queryset = queryset.filter(
                Q(nimi__iregex=rf'{tag}') |
                Q(asukoht__iregex=rf'{tag}')
            )
        return queryset

    def filter_erilised(self, queryset, field_name, value):
        """
        Otsib objekte, kelle sünniaeg on antud kuupäevaga seotud
        :param queryset:
        :param field_name:
        :param value: # Kuupäev stringina, nt "1913-12-31"
        :return: queryset
        """
        tags = value.split('-')
        try:
            aasta = int(tags[0])
            kuu = int(tags[1])
            p2ev = int(tags [2])
            _ = datetime(aasta, kuu, p2ev) # kontrollime, et kuupäev on korrektne
        except (ValueError, IndexError):
            return queryset.none()

        if settings.REDIS_INUSE and redis_client.exists('wiki_objektid_erilised'):
            featured_jsondumps = redis_client.get('wiki_objektid_erilised')
            featured = json.loads(featured_jsondumps)
        else:
            featured = self.get_erilised()

        return queryset.filter(
            dob__day=p2ev,
            dob__month=kuu
        ).filter(
            id__in=featured
        ).order_by('hist_year')
    

class ObjektViewSet(viewsets.ModelViewSet):
    queryset = Objekt.objects.all()
    serializer_class = ObjektSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud
    # Järgnev vajalik, et saaks teha filtreeritud API päringuid
    filter_backends = (filters.DjangoFilterBackend,)
    filterset_class = ObjektFilter

    def get_queryset(self):
        return Objekt.objects.daatumitega(self.request)

    def get_view_name(self) -> str:
        return "Kohad"

    def get_view_description(self, html=False) -> str:
        text = "Hooned, rajatised jms."
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class OrganisatsioonFilter(filters.FilterSet):
    nimi = django_filters.CharFilter(field_name='nimi', lookup_expr='icontains')
    sisaldab = django_filters.CharFilter(method='filter_sisaldab')
    erilised = django_filters.CharFilter(method='filter_erilised')

    def get_erilised(
        self, 
    )-> list:
        """
        Tagastab loendi organisatsioonide id-dest, 
        kes on seotud:
        - suure hulga artiklitega, 
        - mitmete isikutega,
        :param queryset: Organisatsioonide queryset
        :return: loend organisatsioonide id-dest, kes on seotud artiklite ja isikutega
        """
        
        TOP_N = 50  # mitu organisatsiooni tagastada
        queryset = Organisatsioon.objects.daatumitega()
        
        # Enim seotud organisatsioonid (artiklid + isikud)
        organisatsioonid_top_seotud = queryset.annotate(
            artikkel_count=Count("artikkel", distinct=True), 
            isik_count=Count("isik", distinct=True)
        )
        organisatsioonid_top_seotud = organisatsioonid_top_seotud.annotate(
            items_total=ExpressionWrapper(
                F("artikkel_count") + 
                F("isik_count"), 
                output_field=IntegerField()
            )
        ).order_by("-items_total").values_list('id', flat=True)

        # Ühendame kõik seotud organisatsioonid
        organisatsioonid_erilised = list(set(organisatsioonid_top_seotud[:TOP_N]))

        if settings.REDIS_INUSE: # salvestame redisesse
            redis_client.set(
                'wiki_organisatsioonid_erilised',
                json.dumps(organisatsioonid_erilised),
                ex=(24 * 60 * 60)
            )
        return organisatsioonid_erilised

    def filter_sisaldab(self, queryset, field_name, value):
        value = value.translate(str.maketrans(TRANSLATION))
        tags = value.split(' ')
        for tag in tags:
            queryset = queryset.filter(nimi__iregex=rf'{tag}')
        return queryset

    def filter_erilised(self, queryset, field_name, value):
        """
        Otsib organisatsioone, kelle sünniaeg on antud kuupäevaga seotud
        :param queryset:
        :param field_name:
        :param value: # Kuupäev stringina, nt "1913-12-31"
        :return: queryset
        """
        tags = value.split('-')
        try:
            aasta = int(tags[0])
            kuu = int(tags[1])
            p2ev = int(tags [2])
            _ = datetime(aasta, kuu, p2ev) # kontrollime, et kuupäev on korrektne
        except (ValueError, IndexError):
            return queryset.none()

        if settings.REDIS_INUSE and redis_client.exists('wiki_organisatsioonid_erilised'):
            featured_jsondumps = redis_client.get('wiki_organisatsioonid_erilised')
            featured = json.loads(featured_jsondumps)
        else:
            featured = self.get_erilised()

        return queryset.filter(
            dob__day=p2ev,
            dob__month=kuu
        ).filter(
            id__in=featured
        ).order_by('hist_year')

    
class OrganisatsioonViewSet(viewsets.ModelViewSet):
    queryset = Organisatsioon.objects.all()
    serializer_class = OrganisatsioonSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud
    # Järgnev vajalik, et saaks teha filtreeritud API päringuid
    filter_backends = (filters.DjangoFilterBackend,)
    filterset_class = OrganisatsioonFilter

    def get_queryset(self):
        return Organisatsioon.objects.daatumitega(self.request)

    def get_view_name(self) -> str:
        return "Asutised"

    def get_view_description(self, html=False) -> str:
        text = "Asutused, organisatsioonid, seltsid jms"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class ArtikkelFilter(filters.FilterSet):
    # Võimaldab API päringuid: https://valgalinn.ee/api/artikkel/?aasta=1913&kuu=10
    aasta = django_filters.NumberFilter(field_name='hist_searchdate', lookup_expr='year')
    kuu = django_filters.NumberFilter(field_name='hist_searchdate', lookup_expr='month')
    p2ev = django_filters.NumberFilter(field_name='hist_searchdate', lookup_expr='day')
    sisaldab = django_filters.CharFilter(method='filter_sisaldab')
    lemma = django_filters.CharFilter(method='filter_lemma')
    erilised = django_filters.CharFilter(method='filter_erilised')

    def get_erilised(self)-> list:
        """
        Tagastab loendi artiklite id-dest, 
        mis on seotud:
        - erilist isikutega, 
        - eriliste organisatsioonidega,
        - eriliste objektidega
        :param queryset: Artiklite queryset
        :return: loend artiklite id-dest, mis on seotud isikute ja organisatsioonidega
        """
        
        queryset = Artikkel.objects.daatumitega()

        artiklid_top_seotud = queryset.filter(
            Q(isikud__id__in=IsikFilter.get_erilised(self)) |
            Q(organisatsioonid__id__in=OrganisatsioonFilter.get_erilised(self)) |
            Q(objektid__id__in=ObjektFilter.get_erilised(self))
        ).values_list('id', flat=True)

        # Ühendame kõik seotud artiklid
        artiklid_erilised = list(set(artiklid_top_seotud))

        if settings.REDIS_INUSE: # salvestame redisesse
            redis_client.set(
                'wiki_artiklid_erilised',
                json.dumps(artiklid_erilised),
                ex=(24 * 60 * 60)
            )

        return artiklid_erilised
    
    def filter_sisaldab(self, queryset, field_name, value):
        value = value.translate(str.maketrans(TRANSLATION))
        tags = value.split(' ')
        for tag in tags:
            queryset = queryset.filter(aasta_ja_kirjeldus__iregex=rf'{tag}')
        return queryset

    def filter_lemma(self, queryset, field_name, value):
        """otsi eesti keele lemmade abil"""
        # value = value.translate(str.maketrans(TRANSLATION))
        queryset = (
            queryset.model.estnltk
                .search(value)
                .mark(value)
        )
        return queryset
    
    def filter_erilised(self, queryset, field_name, value):
        """
        Otsib lugusid, mille toimumine on antud kuupäevaga seotud
        :param queryset:
        :param field_name:
        :param value: # Kuupäev stringina, nt "1913-12-31"
        :return: queryset
        """
        
        tags = value.split('-')
        try:
            aasta = int(tags[0])
            kuu = int(tags[1])
            p2ev = int(tags [2])
            _ = datetime(aasta, kuu, p2ev) # kontrollime, et kuupäev on korrektne
        except (ValueError, IndexError):
            return queryset.none()

        if settings.REDIS_INUSE and redis_client.exists('wiki_artiklid_erilised'):
            featured_jsondumps = redis_client.get('wiki_artiklid_erilised')
            featured = json.loads(featured_jsondumps)
        else:
            featured = self.get_erilised()

        return queryset.filter(
            id__in=featured,
            dob__day=p2ev,
            dob__month=kuu
        ).order_by('hist_year')


class ArtikkelViewSet(viewsets.ModelViewSet):
    queryset = Artikkel.objects.all()
    serializer_class = ArtikkelSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud
    # Järgnev vajalik, et saaks teha filtreeritud API päringuid
    filter_backends = (filters.DjangoFilterBackend,)
    filterset_class = ArtikkelFilter

    def get_queryset(self):
        queryset = Artikkel.objects.daatumitega(self.request). \
            annotate(
                aasta_ja_kirjeldus=Concat(
                    F('yob'), Value(' '), F('kirjeldus'), output_field=CharField()
                ),
        )
        return queryset

    def get_view_name(self) -> str:
        return "Lood"

    def get_view_description(self, html=False) -> str:
        text = "Valga linna kroonika"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text

        
class PiltViewSet(viewsets.ModelViewSet):
    queryset = Pilt.objects.all()
    serializer_class = PiltSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud

    def get_view_name(self) -> str:
        return "Pildid"

    def get_view_description(self, html=False) -> str:
        text = "Kasutatud pildid"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class AllikasViewSet(viewsets.ModelViewSet):
    queryset = Allikas.objects.all()
    serializer_class = AllikasSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud

    def get_view_name(self) -> str:
        return "Allikad"

    def get_view_description(self, html=False) -> str:
        text = "Kasutatud allikad"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class ViideViewSet(viewsets.ModelViewSet):
    queryset = Viide.objects.all()
    serializer_class = ViideSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud

    def get_view_name(self) -> str:
        return "Viited"

    def get_view_description(self, html=False) -> str:
        text = "Kasutatud viited"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class KroonikaViewSet(viewsets.ModelViewSet):
    queryset = Kroonika.objects.none()
    serializer_class = KroonikaSerializer
    http_method_names = ['get', 'head']  # post, put, delete, patch pole lubatud

    # Andmed AWS logidest
    @action(detail=False)
    def monitor(self, request):
        self.text = 'Monitor'
        history = get_aws_log_data(request)
        return Response(history)
    
    # Andmed serveri restartide kohta
    @action(detail=False)
    def restarts(self, request):
        self.text = 'Restardid'
        history = get_aws_restarts_data(request)
        return Response(history)

    def get_view_name(self) -> str:
        return "Kroonika staatus"

    def get_view_description(self, html=False) -> str:
        # Kontrollime kas kasutaja on autenditud ja admin
        user_is_staff = (self.request and self.request.user.is_authenticated and self.request.user.is_staff)
        text = "Kroonika staatus"
        if user_is_staff:
            text = """
            serveri staatuse andmed:<br>
            /api/kroonika/monitor/ - Serveri logiandmed<br>
            /api/kroonika/restarts/ - Serveri restardid<br>
            """
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text

