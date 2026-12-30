"""«Қайта ишга қабул қилиш» (2026-12-30): архивдаги ходим ўз маълумоти билан рўйхатга қайтади, олдинги буйруқлари тарихда қолади."""
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from .models import Employee, EmployeeArchive, EmployeePastEmployment, EmployeeTransfer, ROLE_HR, ROLE_USER, UserProfile
from .orders import order_history
from .staff import collect_staff_stats
from .test_employee_transfer import TransferTestCase


class RehireTestCase(TransferTestCase):
    def setUp(self):
        super().setUp()
        self.dismiss()

    def order(self, action, employee=None, client=None, **data):
        data = {key: value for key, value in data.items() if value is not None}
        with patch('employees.archive_views.timezone.localdate', return_value=date(2026, 12, 30)):
            return (client or self.client).post(
                f'/api/template/employees/{(employee or self.employee).pk}/{action}/', data, format='multipart',
            )

    def dismiss(self, employee=None, **data):
        response = self.order('dismiss', employee, **{
            'dismissal_date': '10/12/2026', 'order_number': '99-к', 'order_date': '09/12/2026', **data,
        })
        self.assertEqual(response.status_code, 200, response.content)

    def rehire(self, employee=None, client=None, **data):
        return self.order('rehire', employee, client, **{
            'department_id': self.other_department.pk, 'section_id': self.new_section.pk, 'staff_position_id': self.new.pk,
            'date_of_employment': '20/12/2026', 'order_number': '120-к', 'order_date': '19/12/2026', **data,
        })


class RehireTests(RehireTestCase):
    def test_the_grade_can_be_changed_by_the_same_order(self):
        Employee.objects.filter(pk=self.employee.pk).update(grade='4')
        self.assertEqual(self.rehire(grade='5*').status_code, 200)
        self.assertEqual(Employee.objects.get(pk=self.employee.pk).grade, '5*')

    def test_the_employee_comes_back_with_the_same_data(self):
        Employee.objects.filter(pk=self.employee.pk).update(phone_number_1='+998 90 111 22 33', passport_series='AA', passport_number='1234567')

        response = self.rehire()

        self.assertEqual(response.status_code, 200, response.content)
        employee = Employee.objects.get(pk=self.employee.pk)
        self.assertEqual((employee.is_deleted, employee.is_active), (False, True))
        self.assertEqual((employee.department, employee.section, employee.position, employee.staff_position),
                         (self.other_department, self.new_section, 'Электрик', self.new))
        self.assertEqual((employee.date_of_employment, employee.hire_order_number, employee.hire_order_date),
                         (date(2026, 12, 20), '120-к', date(2026, 12, 19)))
        self.assertEqual((employee.phone_number_1, employee.passport_number, employee.tabel_number, employee.slug),
                         ('+998 90 111 22 33', '1234567', self.employee.tabel_number, self.employee.slug))
        self.assertFalse(EmployeeArchive.objects.exists())
        self.assertEqual(collect_staff_stats().occupied_for(self.new), 1)
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(self.admin)
        self.assertEqual(web.get(f'/archive/{employee.slug}/').status_code, 404)
        self.assertEqual(web.get(f'/employees/{employee.slug}/edit/').status_code, 200)

    def test_the_former_place_is_free_only_if_it_has_a_vacancy(self):
        """Эски лавозими ҳам бошқаларники каби текширилади: ўрнига одам олинган бўлса, қайтиб бўлмайди."""
        former = {'department_id': self.department.pk, 'section_id': self.section.pk, 'staff_position_id': self.old.pk}
        other = self.make_employee('Токарь', self.department, self.section)
        response = self.rehire(**former)
        self.assertEqual(response.status_code, 400)
        self.assertIn('бўш иш ўрни мавжуд эмас', str(response.json()))
        self.assertTrue(EmployeeArchive.objects.exists())
        self.assertFalse(EmployeePastEmployment.objects.exists())

        other.delete()
        self.assertEqual(self.rehire(**former).status_code, 200)

    def test_the_share_and_the_status_start_again(self):
        Employee.objects.filter(pk=self.employee.pk).update(staff_rate='0.5', work_status='vacation', date_of_change_position=date(2025, 1, 1))
        self.assertEqual(self.rehire().status_code, 200)
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.staff_rate, self.employee.work_status, self.employee.date_of_change_position), (1, None, None))

    def test_dates_and_fields_are_checked(self):
        for data, text in (
            ({'date_of_employment': '09/12/2026'}, 'Ишдан бўшатилган санадан (10/12/2026) олдин'),
            ({'date_of_employment': '31/12/2026'}, 'келажакда'),
            ({'date_of_employment': None}, 'Санани киритинг'),
            ({'order_number': ' '}, 'Буйруқ рақамини киритинг'),
            ({'department_id': None}, 'Янги цехни танланг'),
            ({'staff_position_id': None}, 'Янги лавозимни танланг'),
        ):
            with self.subTest(data=data):
                response = self.rehire(**data)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(text, str(response.json()))
        self.assertTrue(Employee.objects.get(pk=self.employee.pk).is_deleted)

    def test_the_login_works_again(self):
        user = User.objects.create_user(username='returned', password='secret123')
        UserProfile.objects.create(user=user, role=ROLE_USER)
        employee = self.make_employee('Слесарь', self.department, self.section, user=user, login='returned')
        self.dismiss(employee)
        self.assertFalse(User.objects.get(pk=user.pk).is_active)

        self.assertEqual(self.rehire(employee).status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password('secret123'))

    def test_only_an_admin_returns_an_admin_or_hr_account(self):
        user = User.objects.create_user(username='old_hr', password='secret123')
        UserProfile.objects.create(user=user, role=ROLE_HR)
        employee = self.make_employee('Слесарь', self.department, self.section, user=user, login='old_hr')
        self.dismiss(employee)

        self.client.force_authenticate(user=self.hr)
        self.assertEqual(self.rehire(employee).status_code, 403)
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(self.rehire(employee).status_code, 200)

    def test_only_an_archived_employee_and_only_admin_or_hr(self):
        self.client.force_authenticate(user=self.regular)
        self.assertEqual(self.rehire().status_code, 403)
        self.client.force_authenticate(user=self.hr)
        self.assertEqual(self.rehire(self.make_employee('Слесарь', self.department)).status_code, 404)   # ишлаётган ходим
        deleted_by_tb = self.make_employee('Слесарь', self.department, is_deleted=True)
        self.assertEqual(self.rehire(deleted_by_tb).status_code, 404)
        self.assertEqual(self.rehire().status_code, 200)
        self.assertEqual(self.rehire().status_code, 404)   # икки марта эмас


class RehireHistoryTests(RehireTestCase):
    def test_both_periods_stay_in_the_history(self):
        """1-давр: қабул → бекор қилиш; қайта қабул → ўтказиш → яна бекор қилиш."""
        self.assertEqual(self.rehire().status_code, 200)
        transferred = self.order('transfer', department_id=self.department.pk, section_id=self.section.pk,
                                 staff_position_id=self.old.pk, order_number='130-к', order_date='25/12/2026')
        self.assertEqual(transferred.status_code, 200, transferred.content)
        self.dismiss(dismissal_date='28/12/2026', order_number='140-к', order_date='28/12/2026')

        employee = Employee.objects.get(pk=self.employee.pk)
        history = order_history(employee, employee.archive_record)
        self.assertEqual([(event['kind'], event['order_number']) for event in history], [
            ('dismissal', '140-к'), ('transfer', '130-к'), ('rehire', '120-к'), ('dismissal', '99-к'), ('hire', '1-к'),
        ])
        self.assertEqual(history[3]['workplace'], {'position': 'Токарь', 'department': '1 цех', 'section': 'Юридик бўлим'})
        self.assertEqual((history[2]['by'], history[4]['date']), ('staff_admin', date(2020, 1, 15)))
        page = self.html(f'/archive/{employee.slug}/')
        self.assertIn('Қайта ишга қабул қилинган', page)
        places = [page.index(f'№ {number}') for number in ('140-к', '130-к', '120-к', '99-к', '1-к')]
        self.assertEqual(places, sorted(places))

    def test_a_transfer_before_the_dismissal_stays_in_its_own_period(self):
        employee = self.make_employee('Слесарь', self.department, self.section)
        transfer = EmployeeTransfer.objects.create(employee=employee, order_number='5-к', order_date=date(2026, 12, 1),
                                                   to_department_name='1 цех', to_position='Слесарь')
        self.dismiss(employee)
        self.assertLess(transfer.created_at, timezone.now() + timedelta(seconds=1))
        self.assertEqual(self.rehire(employee).status_code, 200)
        kinds = [event['kind'] for event in order_history(Employee.objects.get(pk=employee.pk))]
        self.assertEqual(kinds, ['rehire', 'dismissal', 'transfer', 'hire'])

    def test_the_button_is_only_on_the_archive_card(self):
        archive = self.html(f'/archive/{self.employee.slug}/')
        for text in ('id="openRehireModalButton"', 'id="transfer_date_of_employment"', "const TRANSFER_ACTION = 'rehire';",
                     'id="transfer_staff_position_id"', '"staff_position_id": null'):
            self.assertIn(text, archive)
        self.assertNotIn('id="saveButton"', archive)
        self.assertEqual(self.rehire().status_code, 200)
        for page in ('', 'edit/'):
            html = self.html(f'/employees/{self.employee.slug}/{page}')
            self.assertNotIn('id="openRehireModalButton"', html)
            self.assertNotIn('id="transfer_date_of_employment"', html)
