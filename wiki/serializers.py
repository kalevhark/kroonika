from datetime import datetime
from django.utils.timezone import now

from rest_framework import serializers
from rest_framework.relations import HyperlinkedIdentityField, PrimaryKeyRelatedField
from rest_framework.reverse import reverse
from django.contrib.auth.models import User
from django.db.models import Field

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
from .models import remove_markdown_tags

class ParameterisedHyperlinkedIdentityField(HyperlinkedIdentityField):
    """
    Represents the instance, or a property on the instance, using hyperlinking.

    lookup_fields is a tuple of tuples of the form:
        ('model_field', 'url_parameter')
    """
    lookup_fields = (('pk', 'pk'),)

    def __init__(self, *args, **kwargs):
        self.lookup_fields = kwargs.pop('lookup_fields', self.lookup_fields)
        super(ParameterisedHyperlinkedIdentityField, self).__init__(*args, **kwargs)

    def get_url(self, obj, view_name, request, format):
        """
        Given an object, return the URL that hyperlinks to the object.

        May raise a `NoReverseMatch` if the `view_name` and `lookup_field`
        attributes are not configured to correctly match the URL conf.
        """
        kwargs = {}
        for model_field, url_param in self.lookup_fields:
            attr = obj
            for field in model_field.split('.'):
                attr = getattr(attr,field)
            kwargs[url_param] = attr
        return reverse(view_name, kwargs=kwargs, request=request, format=format)


# TODO: Korrektselt ei tööta, "permissions-detail" ei leita
class UserSerializer(serializers.HyperlinkedModelSerializer):

    class Meta:
        model = User
        fields = ('id', 'username', 'first_name', 'last_name')


# Kasutame serveri monitoorimise info jaoks
class KroonikaSerializer(serializers.HyperlinkedModelSerializer):
    
    class Meta:
        model = Kroonika
        fields = "__all__"


class PiltSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Pilt
        fields = '__all__'


class PiltListingField(serializers.RelatedField):
    def to_representation(self, value):
        return {'pk': value.pk, 'link': value.pilt.url}


class ObjectSerializer(serializers.HyperlinkedModelSerializer):
    id = serializers.ReadOnlyField()
    link = serializers.SerializerMethodField()
    dob = serializers.SerializerMethodField()
    yob = serializers.SerializerMethodField()
    vanus = serializers.SerializerMethodField()
    profiilipilt = serializers.SerializerMethodField()
    kirjeldus_puhastatud = serializers.SerializerMethodField()
    pildid = PiltListingField(many=True, read_only=True)

    def get_link(self, obj):
        return obj.get_absolute_url()

    def get_profiilipilt(self, obj):
        profiilipilt = obj.profiilipilt()
        if profiilipilt:
            return {'pk': profiilipilt.pk, 'link': profiilipilt.pilt.url}
        else:
            return None

    def get_kirjeldus_puhastatud(self, obj):
        return remove_markdown_tags(obj)

    def get_dob(self, obj):
        return obj.dob

    def get_yob(self, obj):
        return obj.yob

    def get_vanus(self, obj):
        try:
            query_date = self.context['request'].query_params.get('erilised').split('-')
            on_date = datetime(
                *map(int, query_date)  # This will convert each part of the query_date to an integer
            )
        except (KeyError, AttributeError, ValueError):
            on_date = now()
            
        if obj.hist_date:
            years = on_date.year - obj.dob.year
            if (on_date.month, on_date.day) < (obj.dob.month, obj.dob.day):
                years -= 1
            return years
        elif obj.hist_year:
            return on_date.year - obj.yob
        else:
            return None


class IsikSerializer(ObjectSerializer):
    # id = serializers.ReadOnlyField()
    # link = serializers.SerializerMethodField()
    url = ParameterisedHyperlinkedIdentityField(
        view_name='wiki:wiki_isik_detail',
        lookup_fields=(('pk', 'pk'), ('slug', 'slug'))
    )
    nimi = serializers.SerializerMethodField()
    # dob = serializers.SerializerMethodField()
    # yob = serializers.SerializerMethodField()
    # vanus = serializers.SerializerMethodField()
    # pildid = PiltListingField(
    #     many=True,
    #     read_only=True,
    # )
    # profiilipilt = serializers.SerializerMethodField()

    # def get_link(self, obj):
    #     return obj.get_absolute_url()

    def get_nimi(self, obj):
        return obj.nimi()

    # def get_profiilipilt(self, obj):
    #     profiilipilt = obj.profiilipilt()
    #     if profiilipilt:
    #         return {'pk': profiilipilt.pk, 'link': profiilipilt.pilt.url}
    #     else:
    #         return None
    
    # def get_dob(self, obj):
    #     return obj.dob

    # def get_yob(self, obj):
    #     return obj.yob

    # def get_vanus(self, obj):
    #     try:
    #         query_date = self.context['request'].query_params.get('erilised').split('-')
    #         print(f"query_date: {query_date}")
    #         on_date = datetime(
    #             int(query_date[0]), 
    #             int(query_date[1]), 
    #             int(query_date[2])
    #         )
    #     except (KeyError, AttributeError):
    #         on_date = now()
            
    #     if obj.hist_date:
    #         years = on_date.year - obj.dob.year
    #         if (on_date.month, on_date.day) < (obj.dob.month, obj.dob.day):
    #             years -= 1
    #         return years
    #     elif obj.hist_year:
    #         return on_date.year - obj.yob
    #     else:
    #         return None
    
    class Meta:
        model = Isik
        fields = '__all__'


class ObjektSerializer(ObjectSerializer):
    # id = serializers.ReadOnlyField()
    # link = serializers.SerializerMethodField()
    url = ParameterisedHyperlinkedIdentityField(
        view_name='wiki:wiki_objekt_detail',
        lookup_fields=(('pk', 'pk'), ('slug', 'slug'))
    )
    # pildid = PiltListingField(
    #     many=True,
    #     read_only=True,
    # )

    # def get_link(self, obj):
    #     return obj.get_absolute_url()

    class Meta:
        model = Objekt
        fields = '__all__'


class OrganisatsioonSerializer(ObjectSerializer):
    # id = serializers.ReadOnlyField()
    # link = serializers.SerializerMethodField()
    url = ParameterisedHyperlinkedIdentityField(
        view_name='wiki:wiki_organisatsioon_detail',
        lookup_fields=(('pk', 'pk'), ('slug', 'slug'))
    )
    # pildid = PiltListingField(
    #     many=True,
    #     read_only=True,
    # )

    # def get_link(self, obj):
    #     return obj.get_absolute_url()

    class Meta:
        model = Organisatsioon
        fields = '__all__'


from wiki.templatetags.regex_highlight import (
    mark_matches_filter as mark_matches,
    mark_headline_filter as mark_headline,
)

class ArtikkelSerializer(ObjectSerializer):
    # id = serializers.ReadOnlyField()
    # link = serializers.SerializerMethodField()
    url = ParameterisedHyperlinkedIdentityField(
        view_name='wiki:wiki_artikkel_detail',
        lookup_fields=(('pk', 'pk'), ('slug', 'slug'))
    )
    # dob = serializers.SerializerMethodField()
    # yob = serializers.SerializerMethodField()
    kirjeldus_lyhike = serializers.SerializerMethodField()
    kirjeldus_marked = serializers.SerializerMethodField()
    kirjeldus_marked_headline = serializers.SerializerMethodField()

    # pildid = PiltListingField(
    #     many=True,
    #     read_only=True,
    # )

    # def get_link(self, obj):
    #     return obj.get_absolute_url()
    
    # def get_dob(self, obj):
    #     return obj.dob
    
    # def get_yob(self, obj):
    #     return obj.yob
    
    def get_kirjeldus_lyhike(self, obj):
        return obj.kirjeldus_lyhike

    def get_kirjeldus_marked(self, obj):
        if query := self.context['request'].query_params.get('sisaldab'): # regex põhine päring
            return str(mark_matches(obj.kirjeldus, query))
        if query := self.context['request'].query_params.get('lemma'): # lemma põhine päring
            return obj.kirjeldus_marked
        return None

    def get_kirjeldus_marked_headline(self, obj):
        if query := self.context['request'].query_params.get('sisaldab'): # regex põhine päring
            hl_arg = f"{query}::120:20"
            return str(mark_headline(obj.kirjeldus, hl_arg))
        if query := self.context['request'].query_params.get('lemma'): # lemma põhine päring
            return obj.kirjeldus_marked_headline
        return None
            
    class Meta:
        model = Artikkel
        # fields = '__all__'
        exclude = (
            'lehekylg', # TODO:Kuni Kroonika kõrvaldamiseni
            'kroonika', # TODO:Kuni Kroonika kõrvaldamiseni
            'hist_searchdate',
            'kirjeldus_lemma_map', 
            'kirjeldus_lemmas', 
            'search_vector',
            'created_by', 
            'inp_date', 
            'last_accessed', 
            'mod_date', 
            'total_accessed', 
            'updated_by', 
        )


class AllikasSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Allikas
        fields = '__all__'


class ViideSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Viide
        fields = '__all__'







    