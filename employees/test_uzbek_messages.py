"""Сайт тўлиқ ўзбекча (кирилл; лотин тилини latin.js ўгиради): DRF/Django нинг инглизча хабарлари, хато саҳифалари,
админ панелидаги номлар. Бошқа тизимлар (сервис калити) хабарларни олдингидек олади (employees/drf_messages.py)."""
import inspect
import re

from django.contrib import admin
from django.contrib.auth.models import User
from django.core import validators as django_validators
from django.db import models as django_models
from django.db.models.constraints import BaseConstraint
from django.test import Client, RequestFactory, TestCase, override_settings
from django.views import defaults as default_views
from django.views.csrf import csrf_failure
from rest_framework import exceptions, fields, pagination, relations, serializers, validators
from rest_framework.exceptions import ErrorDetail
from rest_framework.test import APIClient

from . import models as employee_models
from .drf_messages import translate_errors, translate_message
from .models import ROLE_ADMIN, Department, Employee, UserProfile

CYRILLIC_RE = re.compile(r'[Ѐ-ӿ]')
SERVICE_KEY = 'uzbek-messages-test-key-0123456789abcdef'

# Рус тилига хос белгилар ва сўз охирлари (ўзбекча номларда учрамайди).
RUSSIAN_RE = re.compile(r'[ыщЫЩ]|(ние|ция|ость|ный|ная|ное|ные|ого)\b')


def sample_text(template):
    """«Ensure this field has no more than {max_length} characters.» → «… no more than 5 characters.»"""
    text = re.sub(r'\{(\w+)(?::[^}]*)?\}', '5', template)
    return re.sub(r'%\((\w+)\)[sd]', '5', text).replace('%(value)r', "'x'")


def default_messages():
    """DRF ва Django да ўрнатилган барча стандарт хато матнлари (шаблон кўринишида)."""
    found = set()
    for module in (fields, relations, serializers):
        for _, cls in inspect.getmembers(module, inspect.isclass):
            found.update(str(message) for message in getattr(cls, 'default_error_messages', {}).values())
    for _, cls in inspect.getmembers(exceptions, inspect.isclass):
        if issubclass(cls, exceptions.APIException):
            found.add(str(cls.default_detail))
    for _, cls in inspect.getmembers(validators, inspect.isclass):
        message = getattr(cls, 'message', None)
        if isinstance(message, str) or hasattr(message, '_proxy____cast'):
            found.add(str(message))
    for _, obj in inspect.getmembers(django_validators):
        message = getattr(obj, 'message', None)
        if message is not None and not isinstance(message, property):
            found.add(str(message))
    for message in django_validators.DecimalValidator.messages.values():
        found.add(str(message))
    found.update(str(message) for message in django_models.Field.default_error_messages.values())
    found.add(str(BaseConstraint.default_violation_error_message))
    found.add(str(pagination.PageNumberPagination.invalid_page_message))
    # Сон билан ўзгарадиган (ngettext) ва бир неча бўлакдан йиғиладиган хабарлар — тайёр кўринишда:
    found.update({
        'Ensure this value has at most 5 characters (it has 7).',
        'Ensure this value has at least 5 characters (it has 2).',
        'Ensure that there are no more than 5 digits in total.',
        'Ensure that there are no more than 2 decimal places.',
        'Ensure that there are no more than 3 digits before the decimal point.',
        'Request was throttled. Expected available in 30 seconds.',
        'Request was throttled. Expected available in 1 second.',
        'No Employee matches the given query.',
        'CSRF Failed: CSRF token missing.',
        'JSON parse error - Expecting value: line 1 column 1 (char 0)',
    })
    return {message for message in found if message and message != 'None' and not message.startswith(('<', '{'))}


class TranslationTableTests(TestCase):
    def test_every_default_drf_and_django_message_becomes_uzbek(self):
        messages = default_messages()
        self.assertGreater(len(messages), 80)
        for template in sorted(messages):
            text = sample_text(template)
            with self.subTest(message=text):
                translated = translate_message(text)
                self.assertRegex(translated, CYRILLIC_RE)
                self.assertNotRegex(translated, r'\{\w+\}')   # ўрнига қиймат қўйилган

    def test_values_from_the_message_are_kept(self):
        self.assertEqual(translate_message('Ensure this field has no more than 20 characters.'), 'Кўпи билан 20 та белги киритиш мумкин.')
        self.assertEqual(translate_message('"Q" is not a valid choice.'), '«Q» — рўйхатда йўқ қиймат.')
        self.assertEqual(
            translate_message('Date has wrong format. Use one of these formats instead: DD.MM.YYYY, DD/MM/YYYY, YYYY-MM-DD.'),
            'Сана нотўғри киритилган. Шу кўринишда киритинг: КК.ОО.ЙЙЙЙ, КК/ОО/ЙЙЙЙ, ЙЙЙЙ-ОО-КК.',
        )
        self.assertEqual(translate_message('Request was throttled. Expected available in 42 seconds.'),
                         'Сўровлар жуда кўп. 42 сониядан кейин қайта уриниб кўринг.')

    def test_our_own_messages_and_other_text_are_left_alone(self):
        for text in ('Бўлим танланган цехга тегишли эмас.', 'Шерзод', 'ZIP', '', 'This is just some text.'):
            with self.subTest(text=text):
                self.assertEqual(translate_message(text), text)

    def test_nested_errors_keep_their_codes(self):
        data = {'rows': [{'first_name': [ErrorDetail('This field is required.', code='required')]}], 'detail': 'Not found.'}
        translated = translate_errors(data)
        message = translated['rows'][0]['first_name'][0]
        self.assertEqual(message, 'Бу майдонни тўлдириш мажбурий.')
        self.assertEqual(message.code, 'required')
        self.assertEqual(translated['detail'], 'Топилмади.')


@override_settings(EMPLOYEE_SERVICE_API_KEYS=[SERVICE_KEY])
class ApiErrorLanguageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='uz_msg_admin', password='Secret-Password-1')
        UserProfile.objects.create(user=self.admin, role=ROLE_ADMIN, face_id_login_enabled=False)
        self.browser = APIClient()
        self.browser.force_authenticate(user=self.admin)
        self.service = APIClient(HTTP_X_EMPLOYEE_SERVICE_KEY=SERVICE_KEY)
        self.department = Department.objects.create(name='1-Цех')
        self.employee = Employee.objects.create(tabel_number='700', first_name='Али', last_name='Валиев', department=self.department)

    def test_the_site_gets_field_errors_in_uzbek(self):
        response = self.browser.post('/api/template/employees/', {
            'first_name': 'А', 'last_name': 'Б', 'tabel_number': '701', 'date_of_birth': '31-31-2000', 'gender': 'Q',
            'department_id': 999999,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertIn('КК.ОО.ЙЙЙЙ', body['date_of_birth'][0])
        self.assertEqual(body['gender'], ['«Q» — рўйхатда йўқ қиймат.'])
        self.assertEqual(body['department_id'], ['Танланган ёзув топилмади (ID 999999).'])

    def test_required_fields_not_found_and_wrong_method_are_uzbek(self):
        self.assertEqual(self.browser.post('/api/template/departments/', {}, format='json').json(), {'name': ['Бу майдонни тўлдириш мажбурий.']})
        self.assertEqual(self.browser.get('/api/template/employees/999999/').json(), {'detail': 'Сўралган маълумот топилмади.'})
        self.assertEqual(self.browser.put('/api/template/employees/stats/', {}, format='json').json(),
                         {'detail': 'Бу манзилда PUT сўрови ишламайди.'})

    def test_a_stale_page_and_a_lost_session_are_explained_in_uzbek(self):
        stale = Client(enforce_csrf_checks=True)
        stale.force_login(self.admin)
        response = stale.post('/api/template/departments/', {'name': 'Т'}, content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()['detail'].startswith('Саҳифа эскирган'))

        anonymous = Client().get('/api/template/employees/')
        self.assertIn(anonymous.status_code, (401, 403))
        self.assertTrue(anonymous.json()['detail'].startswith('Тизимга кирмагансиз'))

    def test_other_systems_with_the_service_key_get_the_messages_unchanged(self):
        """TB ва docflow — сервис калити билан: улар `code` га таянади, матн олдингидек қолади."""
        response = self.service.post('/api/v1/departments/', {}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'name': ['This field is required.']})
        self.assertEqual(self.service.get('/api/v1/employees/no-such-slug/').json(), {'detail': 'No Employee matches the given query.'})

    def test_successful_responses_are_not_touched(self):
        response = self.browser.get(f'/api/template/employees/{self.employee.pk}/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('"Али"', response.content.decode('utf-8'))


class ErrorPageTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def assert_uzbek_page(self, response, status, heading):
        self.assertEqual(response.status_code, status)
        html = response.content.decode('utf-8')
        self.assertIn(heading, html)
        self.assertIn('app/latin.js', html)   # «Özbek (lotin)» танланган бўлса, саҳифа лотинча кўринади
        self.assertIn('<html lang="uz">', html)
        self.assertNotIn('Not Found', html)

    def test_missing_page(self):
        self.assert_uzbek_page(Client().get('/no-such-page/'), 404, 'Саҳифа топилмади')

    def test_server_error_bad_request_and_forbidden(self):
        request = self.factory.get('/')
        self.assert_uzbek_page(default_views.server_error(request), 500, 'Серверда хато')
        self.assert_uzbek_page(default_views.bad_request(request, Exception()), 400, 'Нотўғри сўров')
        self.assert_uzbek_page(default_views.permission_denied(request, Exception()), 403, 'Рухсат йўқ')

    def test_csrf_failure_on_a_form(self):
        self.assert_uzbek_page(csrf_failure(self.factory.post('/login/'), reason='CSRF cookie not set.'), 403, 'Саҳифа эскирган')
        response = Client(enforce_csrf_checks=True).post('/login/', {'username': 'x', 'password': 'y'})
        self.assert_uzbek_page(response, 403, 'Саҳифа эскирган')


class AdminLanguageTests(TestCase):
    def test_every_model_and_field_has_an_uzbek_name(self):
        for model in employee_models.__dict__.values():
            if not (inspect.isclass(model) and issubclass(model, django_models.Model) and model._meta.app_label == 'employees'):
                continue
            if model._meta.abstract:
                continue
            names = [str(model._meta.verbose_name), str(model._meta.verbose_name_plural)]
            names += [str(field.verbose_name) for field in model._meta.get_fields()
                      if getattr(field, 'concrete', False) and not field.auto_created]
            for name in names:
                with self.subTest(model=model.__name__, name=name):
                    self.assertRegex(name, CYRILLIC_RE)
                    self.assertNotRegex(name, RUSSIAN_RE)

    def test_the_admin_texts_and_the_latin_script(self):
        from django.conf import settings

        jazzmin = settings.JAZZMIN_SETTINGS
        for key in ('site_title', 'site_header', 'site_brand', 'welcome_sign'):
            self.assertRegex(jazzmin[key], CYRILLIC_RE)
        self.assertEqual(jazzmin['custom_js'], 'app/latin.js')
        for model_admin in admin.site._registry.values():
            for action in getattr(model_admin, 'actions', None) or []:
                if callable(getattr(model_admin, action, None)):
                    self.assertRegex(str(getattr(model_admin, action).short_description), CYRILLIC_RE)

    def test_the_admin_list_page_shows_uzbek_names(self):
        user = User.objects.create_superuser(username='uz_super', password='Secret-Password-1')
        client = Client()
        client.force_login(user)
        html = client.get('/admin/employees/employee/').content.decode('utf-8')
        self.assertIn('Ходимлар', html)
        self.assertIn('app/latin.js', html)


class UiLeftoversTests(TestCase):
    def test_no_russian_or_english_labels_are_left_in_the_templates(self):
        from pathlib import Path

        templates = Path(__file__).parent / 'templates'
        text = '\n'.join(path.read_text(encoding='utf-8') for path in templates.rglob('*.html'))
        for leftover in ('Сервис сотрудников', '>Excel import<', 'Admin, HR', 'Face ID preview', 'dd/mm/yyyy'):
            with self.subTest(leftover=leftover):
                self.assertNotIn(leftover, text)

    def test_pages_load_the_browser_error_translation(self):
        user = User.objects.create_user(username='uz_page_admin', password='Secret-Password-1')
        UserProfile.objects.create(user=user, role=ROLE_ADMIN, face_id_login_enabled=False)
        client = Client()
        self.assertIn('app/browser_errors.js', client.get('/login/').content.decode('utf-8'))
        client.force_login(user)
        self.assertIn('app/browser_errors.js', client.get('/employees/').content.decode('utf-8'))
