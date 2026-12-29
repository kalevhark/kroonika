from datetime import datetime
import time

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from wiki.models import Artikkel, Isik, Organisatsioon, Objekt

class APITestWikiListingCase(TestCase):
    """
    wiki API Test Case
    """
    def setUp(self) -> None:
        # Every test needs access to the request factory.
        self.factory = RequestFactory()
        # Create an instance of a GET request.
        self.request = self.factory.get('/')
        middleware = SessionMiddleware(lambda x: x)
        middleware.process_request(self.request)
        self.request.session.save()
        # self.user = User.objects.get(id=1)
        self.request.user = AnonymousUser()

    def test_allrouters_listing_api(self):
        self.list_api_routers = self.client.get('/api/', format='json')
        self.assertEqual(self.list_api_routers.status_code, 200)
        routers = ['artikkel', 'isik', 'organisatsioon', 'objekt', 'pilt', 'i', 'j']
        for router in routers:
            self.assertTrue(router in self.list_api_routers.json().keys())

    def test_artikkel_listing_api(self):
        count = Artikkel.objects.daatumitega(request=self.request).count()
        self.list_api_result = self.client.get('/api/artikkel/', format='json')
        self.assertEqual(self.list_api_result.json()["count"], count)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_artikkel_detail_api(self):
        id = 1000
        slug = Artikkel.objects.get(id=id).slug
        self.list_api_result = self.client.get(f'/api/artikkel/{id}/', format='json')
        self.assertEqual(self.list_api_result.json()["slug"], slug)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_isik_listing_api(self):
        count = Isik.objects.daatumitega(request=self.request).count()
        self.list_api_result = self.client.get('/api/isik/', format='json')
        self.assertEqual(self.list_api_result.json()["count"], count)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_isik_detail_api(self):
        id = 19 # Johannes Märtson
        slug = Isik.objects.get(id=id).slug
        self.list_api_result = self.client.get(f'/api/isik/{id}/', format='json')
        self.assertEqual(self.list_api_result.json()["slug"], slug)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_organisatsioon_listing_api(self):
        count = Organisatsioon.objects.daatumitega(request=self.request).count()
        self.list_api_result = self.client.get('/api/organisatsioon/', format='json')
        self.assertEqual(self.list_api_result.json()["count"], count)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_organisatsioon_detail_api(self):
        id = 13 # Säde selts
        slug = Organisatsioon.objects.get(id=id).slug
        self.list_api_result = self.client.get(f'/api/organisatsioon/{id}/', format='json')
        self.assertEqual(self.list_api_result.json()["slug"], slug)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_objekt_listing_api(self):
        count = Objekt.objects.daatumitega(request=self.request).count()
        self.list_api_result = self.client.get('/api/objekt/', format='json')
        self.assertEqual(self.list_api_result.json()["count"], count)
        self.assertEqual(self.list_api_result.status_code, 200)

    def test_objekt_detail_api(self):
        id = 13 # Jaani kirik
        slug = Objekt.objects.get(id=id).slug
        self.list_api_result = self.client.get(f'/api/objekt/{id}/', format='json')
        self.assertEqual(self.list_api_result.json()["slug"], slug)
        self.assertEqual(self.list_api_result.status_code, 200)

    def tearDown(self) -> None:
        super().tearDown()


class APITestWikiFeaturedListingCase(TestCase):
    """
    wiki API featured object listing Test Case
    """
    def setUp(self) -> None:
        # Every test needs access to the request factory.
        self.factory = RequestFactory()
        # Create an instance of a GET request.
        self.request = self.factory.get('/')
        middleware = SessionMiddleware(lambda x: x)
        middleware.process_request(self.request)
        self.request.session.save()
        # self.user = User.objects.get(id=1)
        self.request.user = AnonymousUser()
        self.max_month = 2

    def test_erilised_listing_api(self):
        """
        Test API listing for Isik model with date filters
        """
        y = datetime.now().year
        for model in [Artikkel, Isik, Organisatsioon, Objekt]:
            model_name = model.__name__.lower()
            for m in range(1, self.max_month + 1):
                for d in range(1, 32):
                    self.list_api_result = self.client.get(
                        f'/api/{model_name}/?erilised={y}-{m}-{d}', 
                        format='json'
                    )
                    self.assertEqual(
                        self.list_api_result.status_code, 
                        200, 
                        msg=f"Failed for date: {y}-{m}-{d}"
                    )

    def test_erilised_listing_api_time(self):
        """
        Test API listing for Isik model with date filters
        """
        y = datetime.now().year
        time_start = datetime.now()
        for model in [Artikkel, Isik, Organisatsioon, Objekt]:
            model_name = model.__name__.lower()
            for m in range(1, 2):
                for d in range(1, 2):
                    self.list_api_result = self.client.get(
                        f'/api/{model_name}/?erilised={y}-{m}-{d}', 
                        format='json'
                    )
        time_stopp = datetime.now() - time_start
        self.assertTrue(time_stopp.seconds < 1, f'Laadimisaeg: {time_stopp.seconds}.{time_stopp.microseconds}')
        
    def tearDown(self) -> None:
        super().tearDown()