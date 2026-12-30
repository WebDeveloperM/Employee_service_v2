"""Ишга қабул қилиш буйруғи рақами ва санаси (2026-12-30): администратор ва HR киритади ва кўради, API жавобларида йўқ."""
from datetime import date

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from .models import Employee, ROLE_USER, UserProfile
from .test_staff import StaffTestCase


class HireOrderTests(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.employee = self.make_employee('Токарь', self.department, self.section)
        self.url = f'/api/employees/{self.employee.slug}/'

    def save(self, **data):
        return self.client.patch(self.url, data, format='multipart')

    def saved(self):
        self.employee.refresh_from_db()
        return self.employee.hire_order_number, self.employee.hire_order_date

    def html(self, path, user=None):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(user or self.admin)
        response = web.get(path)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_new_employee_is_saved_with_the_order(self):
        page = self.html('/employees/create/')
        self.assertIn('id="hire_order_number"', page)
        self.assertIn('id="hire_order_date"', page)

        response = self.client.post('/api/template/employees/', {
            'first_name': 'Али', 'last_name': 'Валиев', 'tabel_number': '555', 'hire_order_number': ' 245-к ', 'hire_order_date': '19/12/2026',
        }, format='multipart')

        self.assertEqual(response.status_code, 201, response.content)
        created = Employee.objects.get(tabel_number='555')
        self.assertEqual((created.hire_order_number, created.hire_order_date), ('245-к', date(2026, 12, 19)))

    def test_the_order_date_is_today_only_for_a_new_employee(self):
        today = timezone.localdate().strftime('%d/%m/%Y')

        self.assertIn(f'id="hire_order_date" value="{today}"', self.html('/employees/create/'))
        for page in (f'/employees/{self.employee.slug}/', f'/employees/{self.employee.slug}/edit/'):
            self.assertIn('id="hire_order_date" value=""', self.html(page))   # эски ходимга бугунги сана ёзилиб қолмасин

    def test_date_fields_have_a_calendar(self):
        for page in ('/employees/create/', f'/employees/{self.employee.slug}/edit/'):
            html = self.html(page)
            for field in ("'date_of_birth', { pastOnly: true }", "'date_of_employment'", "'hire_order_date'"):
                self.assertIn(f'attachDateInput({field})', html)

    def test_changed_cleared_and_left_alone(self):
        self.assertEqual(self.save(hire_order_number='1-к', hire_order_date='01/02/2026').status_code, 200)
        self.assertEqual(self.saved(), ('1-к', date(2026, 2, 1)))
        self.assertEqual(self.save(first_name='Янги').status_code, 200)   # TB ва бошқа тизимлар буйруқни юбормайди
        self.assertEqual(self.saved(), ('1-к', date(2026, 2, 1)))
        for wrong in ({'hire_order_date': '31/02/2026'}, {'hire_order_number': 'x' * 51}):
            response = self.save(**wrong)
            self.assertEqual((response.status_code, list(response.json())), (400, list(wrong)))
        self.assertEqual(self.save(hire_order_number='', hire_order_date='').status_code, 200)
        self.assertEqual(self.saved(), ('', None))

    def test_only_admin_and_hr_see_it_and_the_api_does_not_return_it(self):
        answer = self.save(hire_order_number='777-к', hire_order_date='19/12/2026')
        worker = User.objects.create_user(username='worker', password='secret123')
        UserProfile.objects.create(user=worker, role=ROLE_USER)
        Employee.objects.filter(pk=self.employee.pk).update(user=worker)

        card = f'/employees/{self.employee.slug}/'
        self.assertRegex(self.html(card), r'id="hire_order_number" value="777-к"[^>]*disabled')
        edit = self.html(f'{card}edit/')
        self.assertRegex(edit, r'id="hire_order_date" value="19/12/2026"')
        self.assertNotRegex(edit, r'id="hire_order_date"[^>]*disabled')
        self.assertNotIn('id="hire_order_', self.html(card, worker))
        for response in (answer, self.client.get(self.url), self.client.get('/api/template/employees/')):
            self.assertNotIn('hire_order', response.content.decode())
