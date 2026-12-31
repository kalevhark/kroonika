from django.utils.safestring import mark_safe

import django_filters
from django_filters import rest_framework as filters

from rest_framework import viewsets
from rest_framework.response import Response

from .models import Ilm, Jaam
from .serializers import IlmSerializer, JaamSerializer
# from ilm.utils.utils import get_forecasts, get_ilmateenistus_now
from ilm.utils import utils

class IlmFilter(filters.FilterSet):
    # Võimaldab API päringuid: http://18.196.203.237:8000/api/i/?m=2&y=2013&d=24&h=12
    # või http://18.196.203.237:8000/api/i/?y=2013
    m = django_filters.NumberFilter(field_name='timestamp', lookup_expr='month')
    y = django_filters.NumberFilter(field_name='timestamp', lookup_expr='year')
    d = django_filters.NumberFilter(field_name='timestamp', lookup_expr='day')
    h = django_filters.NumberFilter(field_name='timestamp', lookup_expr='hour')


from rest_framework.decorators import action
from rest_framework.response import Response

from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Ilm, Jaam
from .serializers import IlmChartSerializer

from ilm.utils import ephem_api
from ilm.utils import ilmateenistus_api
from ilm.utils import yrno_api

class IlmViewSet(viewsets.ModelViewSet):
    queryset = Ilm.objects.all().order_by('-timestamp')
    serializer_class = IlmSerializer
    # Järgnev vajalik, et saaks teha filtreeritud API päringuid
    filter_backends = (filters.DjangoFilterBackend,)
    filterset_class = IlmFilter
    text = ''

    @action(detail=False)
    def chart(self, request):
        ilmateenistus = ilmateenistus_api.IlmateenistusAPI()
        yrno = yrno_api.YrnoAPI()

        station = get_object_or_404(Jaam, pk=1)
        now = timezone.now()
        start = now - timedelta(hours=24)
    
        observations_qs = (
            Ilm.objects.filter(
                station=station,
                timestamp__gt=start,
                timestamp__lte=now,
            )
            .only("timestamp", *IlmChartSerializer.line_fields,
                    "windspeed", "winddirection", "phenomenon")
            .order_by("timestamp", "pk")
        ).values()
        observations = [obs for obs in observations_qs]
        
        # Lisame viimased ilmaandmed
        observations_now = ilmateenistus.get_observation_now()
        observations.append(observations_now)

        forecasts = {
            'ilmateenistus': ilmateenistus.get_forecast(),
            'yrno': yrno.get_forecast()
        }        

        data = IlmChartSerializer(
            {
                'observations': observations,
                'forecasts': forecasts
            }
        ).data

        return Response({
            "station": station.name,
            "start": int(start.timestamp() * 1000),
            "now": int(now.timestamp() * 1000),
            "data": data,
            "daylight_plot_bands": ephem_api.plot_bands(now)
        })

    @action(detail=False)
    def forecasts(self, request):
        self.text = 'Ilmaennustus 48h'
        forecasts = utils.get_forecasts()
        return Response(forecasts)

    @action(detail=False)
    def now(self, request):
        self.text = 'Hetkeilm'
        hetkeilm = utils.get_ilmateenistus_now()
        return Response(hetkeilm)

    def get_view_name(self) -> str:
        return ' - '.join(["Ilmaandmed", self.text])

    def get_view_description(self, html=False) -> str:
        if self.text:
            text = self.text
        else:
            text = """
            Valga linna ilmaandmed:<br>
            /api/i?y=aasta<br>
            /api/i?y=aasta&m=kuu<br>
            /api/i?y=aasta&m=kuu&d=päev<br>
            /api/i?y=aasta&m=kuu&d=päev&h=tund<br>
            /api/i/now/ - Valga linna hetkeilm<br>
            /api/i/forecasts/ - Valga linna ilmaennustus erinevatest allikatest
            """
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text


class JaamViewSet(viewsets.ModelViewSet):
    queryset = Jaam.objects.all()
    serializer_class = JaamSerializer

    def get_view_name(self) -> str:
        return "Ilmajaamad"

    def get_view_description(self, html=False) -> str:
        text = "Valga linna ilmajaamad"
        if html:
            return mark_safe(f"<p>{text}</p>")
        else:
            return text

