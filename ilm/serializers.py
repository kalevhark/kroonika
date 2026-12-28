from rest_framework import serializers
from .models import Ilm, Jaam

class IlmSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Ilm
        fields = '__all__'


class IlmChartSerializer(serializers.BaseSerializer):
    """Serialize chronologically ordered Ilm observations for Highcharts."""

    line_fields = ("airtemperature", "airpressure", "precipitations")

    def to_representation(self, observations):
        data = {field: [] for field in self.line_fields}
        data["wind"] = []

        for obs in observations:
            timestamp_ms = int(obs.timestamp.timestamp() * 1000)

            for field in self.line_fields:
                value = getattr(obs, field)
                data[field].append([
                    timestamp_ms,
                    float(value) if value is not None else None,
                ])

            # Zero is a valid speed or direction; only skip missing values.
            if obs.windspeed is not None and obs.winddirection is not None:
                data["wind"].append([
                    timestamp_ms,
                    float(obs.windspeed),
                    obs.winddirection,
                ])

        return data


class JaamSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Jaam
        fields = '__all__'


