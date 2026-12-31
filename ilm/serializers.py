from datetime import datetime

from rest_framework import serializers

from .models import Ilm, Jaam
from .helpers import get_forecast_at

class IlmSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Ilm
        fields = '__all__'


class IlmChartSerializer(serializers.BaseSerializer):
    """Serialize chronologically ordered Ilm observations for Highcharts."""

    line_fields = ("airtemperature", "airpressure", "precipitations")

    def _normalise_last24h_data(
        self,
        observations: dict
    ) -> dict:
        data = {'last24h_ilmateenistus_' + field: [] for field in self.line_fields}
        data["last24h_ilmateenistus_wind"] = []
        # data["last24h_ilmateenistus_symbol"] = []

        for obs in observations:
            print(obs['timestamp'])
            timestamp_ms = obs['timestamp'].timestamp() * 1000

            for field in self.line_fields:
                # value = getattr(obs, field)
                value = obs[field]
                data['last24h_ilmateenistus_' + field].append([
                    timestamp_ms,
                    float(value) if value is not None else None,
                ])

            # Zero is a valid speed or direction; only skip missing values.
            if obs['windspeed'] is not None and obs['winddirection'] is not None:
                data["last24h_ilmateenistus_wind"].append([
                    timestamp_ms,
                    float(obs['windspeed']),
                    obs['winddirection'],
                ])

            # Symbols for phenomenon
            # if obs.phenomenon is not None:
            #     # data["last24h_ilmateenistus_symbol"].append(ilman2htus_yrnosymboliks(veebiandmed['phenomenon'], veebiandmed['timestamp']))
            #     data["last24h_ilmateenistus_symbol"].append(
            #         [timestamp_ms,
            #         obs.phenomenon, 
            #         obs.timestamp]
            #     )
        return data

    def _normalise_next48h_data(
        self,
        forecasts: dict
    ) -> dict:
        data = {}
        data["next48h_ilmateenistus_airtemperature"] = []
        data["next48h_ilmateenistus_airpressure"] = []
        data["next48h_ilmateenistus_precipitations"] = []
        data["next48h_ilmateenistus_wind"] = []
        data["next48h_yrno_airtemperature"] = []
        data["next48h_yrno_airpressure"] = []
        data["next48h_yrno_precipitations"] = []
        data["next48h_yrno_precipitations_max"] = []
        data["next48h_yrno_wind"] = []

        for n in range(0, 48):
            forecast_hour_data = {}
            forecast_hour_data['ilmateenistus'] = get_forecast_at(
                meteogram = forecasts['ilmateenistus'], 
                hours_ahead = n
            )
            forecast_hour_data['yrno'] = get_forecast_at(
                meteogram = forecasts['yrno'], 
                hours_ahead = n
            )
            iso_datetime = forecast_hour_data['ilmateenistus']['time']
            timestamp_ms = int(datetime.fromisoformat(iso_datetime).timestamp() * 1000)

            for source in ['ilmateenistus', 'yrno']:
                if forecasts[source].get("error") is not None:
                    continue
                forecast_hour = get_forecast_at(
                    meteogram = forecasts[source],
                    hours_ahead = n
                )
                # airtemperature, airpressure, precipitations
                for field in self.line_fields:
                    value = forecast_hour[field]
                    data[f'next48h_{source}_' + field].append([
                        timestamp_ms,
                        float(value) if value is not None else None,
                    ])
                # precipitations_max for yr.no
                if source == 'yrno':
                    if forecast_hour['precipitations'] is None: 
                        value = forecast_hour['precipitations_max']
                    else:
                        value = round(
                            forecast_hour['precipitations_max'] - 
                            forecast_hour['precipitations'],
                            1
                        )
                    data[f'next48h_{source}_precipitations_max'].append([
                        timestamp_ms,
                        float(value) if value is not None else None,
                    ])
                # wind
                windspeed_value = forecast_hour['windSpeed']
                winddirection_value = forecast_hour['windDirection']
                if windspeed_value is not None and winddirection_value is not None:
                    data[f'next48h_{source}_wind'].append([
                        timestamp_ms,
                        windspeed_value,
                        winddirection_value
                    ])
        return data
    
    def to_representation(self, chart_data):

        # Last 24h data
        observations = chart_data['observations']
        data_last24h = self._normalise_last24h_data(observations)
        
        # Next 48h data
        forecasts = chart_data['forecasts']
        data_next48h = self._normalise_next48h_data(forecasts)

        data = {}
        data.update(data_last24h)
        data.update(data_next48h)

        return data


class JaamSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Jaam
        fields = '__all__'


