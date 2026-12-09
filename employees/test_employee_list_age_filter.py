from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase
from rest_framework.test import APIClient

from .models import Employee, ROLE_ADMIN, UserProfile
from .template_views import born_before_cutoff


EMPLOYEES_URL = '/api/template/employees/'
TODAY = date(2026, 12, 4)


class BornBeforeCutoffTests(TestCase):
    def test_same_day_n_years_ago(self):
        self.assertEqual(born_before_cutoff(31, today=TODAY), date(1995, 12, 4))

    def test_leap_day_falls_back_to_february_28(self):
        # 29.02.2028 дан 31 йил олдин 1997 — кабиса эмас: 28.02.1997 да туғилган 31 га тўлган, 01.03.1997 даги — йўқ.
        self.assertEqual(born_before_cutoff(31, today=date(2028, 2, 29)), date(1997, 2, 28))
        self.assertEqual(born_before_cutoff(32, today=date(2028, 2, 29)), date(1996, 2, 29))

    def test_huge_age_does_not_overflow(self):
        self.assertEqual(born_before_cutoff(10 ** 9, today=TODAY), date(1876, 12, 4))


@mock.patch('employees.template_views.timezone.localdate', return_value=TODAY)
class EmployeeListAgeFilterTests(TestCase):
    """«Ёши» филтри: 30 — 30 ёшгача (30 ёш ҳам киради), 31 га тўлганлар чиқмайди."""

    def setUp(self):
        self.admin = User.objects.create_user(username='age_filter_admin', password='secret123')
        UserProfile.objects.create(user=self.admin, role=ROLE_ADMIN)
        self.api = APIClient()
        self.api.force_authenticate(user=self.admin)
        self.make('AGE29', date(1997, 6, 1))
        self.make('AGE30', date(1996, 6, 1))
        self.make('TURNS31_TOMORROW', date(1995, 12, 5))    # эртага 31 ёш — бугун ҳали 30
        self.make('TURNED31_TODAY', date(1995, 12, 4))      # бугун 31 ёшга тўлди
        self.make('AGE45', date(1981, 3, 15))
        self.make('NOBIRTH', None)
        self.make('OFF25', date(2001, 1, 1), is_active=False)
        self.make('GONE20', date(2006, 1, 1), is_deleted=True)

    def make(self, tabel, date_of_birth, **fields):
        return Employee.objects.create(
            first_name='Ism', last_name=tabel.title(), tabel_number=tabel, date_of_birth=date_of_birth, **fields,
        )

    def tabels(self, max_age, **params):
        response = self.api.get(EMPLOYEES_URL, {'page_size': 100, 'max_age': max_age, **params})
        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload['count'], len(payload['data']))
        return sorted(item['tabel_number'] for item in payload['data'])

    def test_up_to_30_includes_30_year_olds_and_excludes_those_who_turned_31(self, _today):
        self.assertEqual(self.tabels('30'), ['AGE29', 'AGE30', 'OFF25', 'TURNS31_TOMORROW'])

    def test_birthday_today_counts(self, _today):
        self.assertIn('TURNED31_TODAY', self.tabels('31'))
        self.assertEqual(self.tabels('29'), ['AGE29', 'OFF25'])

    def test_employees_without_birth_date_are_not_shown(self, _today):
        self.assertNotIn('NOBIRTH', self.tabels('150'))
        self.assertEqual(len(self.tabels('150')), 6)

    def test_deleted_employees_are_never_found(self, _today):
        self.assertNotIn('GONE20', self.tabels('30'))

    def test_combines_with_status_filter(self, _today):
        self.assertEqual(self.tabels('30', status='active'), ['AGE29', 'AGE30', 'TURNS31_TOMORROW'])
        self.assertEqual(self.tabels('30', status='inactive'), ['OFF25'])

    def test_invalid_age_matches_nobody_instead_of_returning_everything(self, _today):
        for value in ('abc', '-5', '30.5', '3 0', '²', '9' * 5000):
            with self.subTest(value=value[:10]):
                self.assertEqual(self.tabels(value), [])

    def test_empty_age_parameter_changes_nothing(self, _today):
        response = self.api.get(EMPLOYEES_URL, {'page_size': 100, 'max_age': '  '})

        self.assertEqual(response.json()['count'], 7)    # ўчирилмаган барча ходимлар

    def test_huge_age_returns_everyone_with_a_birth_date(self, _today):
        self.assertEqual(len(self.tabels('999999999')), 6)


class EmployeeListAgeFilterPageTests(TestCase):
    def setUp(self):
        admin = User.objects.create_user(username='age_page_admin', password='secret123')
        UserProfile.objects.create(user=admin, role=ROLE_ADMIN)
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(admin)
        self.html = web.get('/employees/').content.decode()

    def test_age_field_lives_in_the_filter_accordion_after_phone(self):
        phone = self.html.index('id="phoneFilter"')
        age = self.html.index('id="ageFilter"')
        table = self.html.index('<table')

        self.assertLess(phone, age)
        self.assertLess(age, table)
        self.assertIn('type="number"', self.html[age - 10:age + 80])
        self.assertIn('ёшгача', self.html[age:table])

    def test_age_is_sent_to_the_api_and_counted_in_the_filter_badge(self):
        helper = self.html[self.html.index('function employeeFilterParams()'):self.html.index('let employeesRequestSeq = 0;')]

        self.assertIn("if (maxAge) params.set('max_age', maxAge);", helper)    # жадвал ва Excel экспорти учун
        self.assertIn("document.getElementById('ageFilter').value.trim() ? 1 : 0", self.html)
