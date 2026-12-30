"""Паспорт серияси ва рақами (2026-12-30): администратор ва HR киритади ва кўради, API жавобларида йўқ."""
from django.contrib.auth.models import User
from django.test import Client
from rest_framework.test import APIClient

from .archive import archive_employee
from .models import Employee, ROLE_USER, UserProfile
from .test_staff import StaffTestCase


class PassportTests(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.employee = self.make_employee('Токарь', self.department, self.section)
        self.url = f'/api/employees/{self.employee.slug}/'

    def save(self, series, number, client=None):
        return (client or self.client).patch(self.url, {'passport_series': series, 'passport_number': number}, format='multipart')

    def saved(self):
        self.employee.refresh_from_db()
        return self.employee.passport_series, self.employee.passport_number

    def html(self, path, user=None):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(user or self.admin)
        response = web.get(path)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_saved_and_cleaned(self):
        for series, number, expected in (
            ('AAA', '1234567', ('AAA', '1234567')),
            ('ab', ' 123 4567 ', ('AB', '1234567')),
            ('АВ', '7654321', ('AB', '7654321')),   # кирилл «АВ»
            ('', '', ('', '')),
        ):
            response = self.save(series, number)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(self.saved(), expected)

    def test_wrong_values_are_refused(self):
        self.save('AA', '1234567')
        for series, number, field in (
            ('A', '1234567', 'passport_series'), ('AAAA', '1234567', 'passport_series'), ('A1', '1234567', 'passport_series'),
            ('ЖЖ', '1234567', 'passport_series'), ('AA', '123456', 'passport_number'), ('AA', '12345678', 'passport_number'),
            ('AA', '12345a7', 'passport_number'), ('AA', '', 'passport_number'), ('', '1234567', 'passport_series'),
        ):
            response = self.save(series, number)
            self.assertEqual(response.status_code, 400, (series, number))
            self.assertEqual(list(response.json()), [field], (series, number))
        self.assertEqual(self.saved(), ('AA', '1234567'))

    def test_other_changes_leave_it_alone(self):
        """TB ва бошқа тизимлар паспортни юбормайди: уларнинг PATCH и уни ўчирмаслиги керак."""
        self.save('AA', '1234567')

        self.assertEqual(self.client.patch(self.url, {'first_name': 'Янги'}, format='json').status_code, 200)
        self.assertEqual(self.saved(), ('AA', '1234567'))

    def test_api_answers_never_contain_it(self):
        answers = [self.save('AA', '1234567')]
        answers += [self.client.get(path) for path in (
            self.url, '/api/employees/', '/api/template/employees/', f'/api/template/employees/{self.employee.pk}/',
        )]
        for response in answers:
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('passport', response.content.decode())
            self.assertNotIn('1234567', response.content.decode())

    def test_only_admin_and_hr_see_and_change_it(self):
        self.save('AA', '1234567')
        worker = User.objects.create_user(username='worker', password='secret123')
        UserProfile.objects.create(user=worker, role=ROLE_USER)
        Employee.objects.filter(pk=self.employee.pk).update(user=worker)
        own = APIClient()
        own.force_authenticate(worker)

        card = f'/employees/{self.employee.slug}/'
        self.assertRegex(self.html(card), r'id="passport_number" value="1234567"[^>]*disabled')
        self.assertRegex(self.html(f'{card}edit/'), r'id="passport_series" value="AA"[^>]*autocapitalize="characters" >')
        own_card = self.html(card, worker)
        self.assertNotIn('id="passport_', own_card)
        self.assertNotIn('1234567', own_card)
        self.assertEqual(self.save('BB', '7654321', own).status_code, 403)
        self.assertEqual(self.saved(), ('AA', '1234567'))

    def test_new_employee_and_archive_card(self):
        self.assertIn('id="passport_series"', self.html('/employees/create/'))
        response = self.client.post('/api/template/employees/', {
            'first_name': 'Али', 'last_name': 'Валиев', 'tabel_number': '555', 'passport_series': 'AD', 'passport_number': '0012345',
        }, format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        created = Employee.objects.get(tabel_number='555')
        self.assertEqual((created.passport_series, created.passport_number), ('AD', '0012345'))

        archive_employee(
            created, dismissal_date='2026-12-30', order_number='1', order_date='2026-12-30', archived_by_username='staff_admin',
        )
        self.assertIn('value="0012345"', self.html(f'/archive/{created.slug}/'))
