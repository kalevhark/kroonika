import configparser
from functools import reduce
from operator import or_

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.chrome.service import Service

from webdriver_manager.chrome import ChromeDriverManager
from webdriver_manager.microsoft import EdgeChromiumDriverManager

# Access configparser to load variable values
config = configparser.ConfigParser(allow_no_value=True)
config.read('%s/settings.ini' % (settings.PROJECT_DIR))

from wiki.models import Artikkel, Isik, Organisatsioon, Objekt
from wiki.tests import test_base
SPECIAL_OBJECTS = test_base.SPECIAL_OBJECTS

def _login_as_admin(cls):
    cls.selenium.get('%s%s' % (cls.host_tobe_tested, '/accounts/logout/'))
    cls.selenium.get('%s%s' % (cls.host_tobe_tested, '/accounts/login/'))
    username_input = cls.selenium.find_element(By.ID, "id_login")
    username_input.send_keys(cls.USERNAME)
    password_input = cls.selenium.find_element(By.ID, "id_password")
    password_input.send_keys(cls.PASSWORD)
    cls.selenium.find_element(By.ID, 'submit').click()

def getData(model):
    detail_view_name = f'wiki:wiki_{model.__name__.lower()}_detail'
    artikkel_qs = Artikkel.objects.filter(kroonika__isnull=True)
    initial_queryset = model.objects.all()
    if model == Artikkel:
        model_ids = artikkel_qs.values_list('id', flat=True)
    else:
        # initial_queryset = model.objects.all()
        viitega = initial_queryset. \
            filter(viited__isnull=False). \
            values_list('id', flat=True)
        artikliga = initial_queryset. \
            filter(artikkel__in=artikkel_qs). \
            values_list('id', flat=True)
        viiteta_artiklita = initial_queryset. \
            filter(viited__isnull=True, artikkel__isnull=True). \
            values_list('id', flat=True)
        model_ids = reduce(or_, [artikliga, viitega, viiteta_artiklita])
    return initial_queryset, model_ids, detail_view_name

class SeleniumTestsChromeBase(StaticLiveServerTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        service = Service()
        options = webdriver.ChromeOptions()
        options.add_argument("--disable-search-engine-choice-screen")
        cls.selenium = webdriver.Chrome(service=service, options=options)
        cls.selenium.implicitly_wait(10)
        cls.USERNAME = config['superuser']['USERNAME']
        cls.PASSWORD = config['superuser']['PASSWORD']
        cls.host_tobe_tested = cls.live_server_url

    @classmethod
    def tearDownClass(cls):
        cls.selenium.quit()
        super().tearDownClass()

    def login_as_admin(cls):
        _login_as_admin(cls)

    def test_driver_manager_chrome(self):
        service = Service()
        options = webdriver.ChromeOptions()
        driver = webdriver.Chrome(service=service, options=options)
        driver.quit()


class SeleniumTestsEdgeBase(StaticLiveServerTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # service = EdgeService(executable_path=EdgeChromiumDriverManager().install())
        # cls.selenium = webdriver.Edge(service=service)
        service = Service()
        options = webdriver.EdgeOptions()
        cls.selenium = webdriver.Edge(service=service, options=options)
        cls.selenium.implicitly_wait(10)
        cls.USERNAME = config['superuser']['USERNAME']
        cls.PASSWORD = config['superuser']['PASSWORD']
        cls.host_tobe_tested = cls.live_server_url

    @classmethod
    def tearDownClass(cls):
        cls.selenium.quit()
        super().tearDownClass()

    def login_as_admin(cls):
        _login_as_admin(cls)
