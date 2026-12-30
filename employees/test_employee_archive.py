"""«Меҳнат шартномасини бекор қилиш» ва «Ҳисобот» (2026-12-30; олдин «Архив»): ходим барча маълумоти билан архивга ўтади."""
from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from .latin import LANG_COOKIE
from .models import (
    Department, Employee, EmployeeArchive, EmployeeDocument, EmployeeReplacement, ROLE_HR, ROLE_USER, Timekeeper, UserProfile,
)
from .staff import collect_staff_stats
from .test_staff import StaffTestCase

REPORT_API = '/api/template/report/'


class ArchiveTestCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.position = self.make_position('Токарь', 1, section=self.section)
        self.employee = self.make_employee('Токарь', self.department, self.section, phone_number_1='+998 90 111 22 33')
        self.web = Client(HTTP_HOST='192.168.101.6')
        self.web.force_login(self.admin)

    def dismiss(self, employee=None, client=None, **data):
        payload = {'dismissal_date': '20/12/2026', 'order_number': ' 245-к ', 'order_date': '19/12/2026', **data}
        with patch('employees.archive_views.timezone.localdate', return_value=date(2026, 12, 29)):
            return (client or self.client).post(
                f'/api/template/employees/{(employee or self.employee).pk}/dismiss/', payload, format='json',
            )

    def make_login(self, employee, role=ROLE_USER):
        user = User.objects.create_user(username=f'login{employee.pk}', password='secret123')
        UserProfile.objects.create(user=user, role=role)
        employee.user, employee.login = user, user.username
        employee.save()
        return user


class DismissTests(ArchiveTestCase):
    def test_the_employee_goes_to_the_archive_with_all_data(self):
        self.employee.refresh_from_db()
        response = self.dismiss()

        self.assertEqual(response.status_code, 200, response.content)
        record = EmployeeArchive.objects.get(employee=self.employee)
        self.assertEqual((record.dismissal_date, record.order_number, record.order_date), (date(2026, 12, 20), '245-к', date(2026, 12, 19)))
        self.assertEqual((record.department_name, record.section_name, record.archived_by_username), ('1 цех', 'Юридик бўлим', 'staff_admin'))
        before = {field.name: getattr(self.employee, field.name) for field in Employee._meta.concrete_fields}
        self.employee.refresh_from_db()
        changed = {name for name, value in before.items() if getattr(self.employee, name) != value}
        self.assertEqual(changed, {'is_active', 'is_deleted', 'updated_at'})   # қолган барча маълумот ўз жойида

    def test_the_employee_leaves_the_lists_and_frees_the_staff_place(self):
        self.assertEqual(collect_staff_stats().occupied_for(self.position), 1)

        self.dismiss()

        self.assertEqual(collect_staff_stats().occupied_for(self.position), 0)
        self.assertEqual(self.client.get('/api/template/employees/').json()['count'], 0)
        self.assertEqual(self.client.get('/api/employees/?no_pagination=true').json(), [])
        for path in ('', 'edit/', 'delete/'):
            self.assertEqual(self.web.get(f'/employees/{self.employee.slug}/{path}').status_code, 404)

    def test_the_login_stops_working_at_once(self):
        user = self.make_login(self.employee)
        session = Client(HTTP_HOST='192.168.101.6')
        session.force_login(user)
        self.assertEqual(session.get(f'/employees/{self.employee.slug}/').status_code, 200)

        self.dismiss()

        self.assertIn('/login/', session.get('/')['Location'])
        self.assertFalse(session.login(username=user.username, password='secret123'))

    def test_timekeeper_and_replacement_links_are_removed(self):
        colleague = self.make_employee('Слесарь', self.department)
        Timekeeper.objects.create(department=self.department, employee=self.employee)
        EmployeeReplacement.objects.create(employee=colleague, substitute=self.employee)
        EmployeeReplacement.objects.create(employee=self.employee, substitute=colleague)

        self.dismiss()

        self.assertFalse(Timekeeper.objects.exists())
        self.assertFalse(EmployeeReplacement.objects.exists())

    def test_wrong_values_are_refused_in_uzbek(self):
        self.employee.date_of_employment = date(2020, 5, 1)
        self.employee.save()
        for data, field, text in (
            ({'dismissal_date': '30/12/2026'}, 'dismissal_date', 'келажакда'),
            ({'order_date': '30/12/2026'}, 'order_date', 'келажакда'),
            ({'dismissal_date': ''}, 'dismissal_date', 'кк/оо/йййй'),
            ({'dismissal_date': '31/02/2026'}, 'dismissal_date', 'кк/оо/йййй'),
            ({'order_date': '19/12/0026'}, 'order_date', 'Йил нотўғри'),
            ({'dismissal_date': '30/04/2020'}, 'dismissal_date', '01/05/2020'),
            ({'order_number': '  '}, 'order_number', 'Буйруқ рақамини киритинг'),
            ({'order_number': '1' * 51}, 'order_number', '50 та'),
        ):
            with self.subTest(data=data):
                response = self.dismiss(**data)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn(text, str(response.json()[field]))
        self.assertFalse(EmployeeArchive.objects.exists())

    def test_today_is_accepted(self):
        today = timezone.localdate().strftime('%d/%m/%Y')
        response = self.client.post(
            f'/api/template/employees/{self.employee.pk}/dismiss/',
            {'dismissal_date': today, 'order_number': '1', 'order_date': today}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_second_request_finds_nobody(self):
        self.assertEqual([self.dismiss().status_code, self.dismiss().status_code], [200, 404])

    def test_who_may_dismiss(self):
        worker, hr = APIClient(), APIClient()
        worker.force_authenticate(self.regular)
        hr.force_authenticate(self.hr)
        self.assertEqual(self.dismiss(client=worker).status_code, 403)
        self.assertEqual(self.dismiss(client=APIClient(HTTP_X_EMPLOYEE_SERVICE_KEY='dev-employee-service-key')).status_code, 403)

        boss = self.make_employee('Бошлиқ')
        self.make_login(boss, ROLE_HR)
        self.assertEqual(self.dismiss(boss, client=hr).status_code, 403)
        self.assertEqual(self.dismiss(boss).status_code, 200)

        own = self.make_employee('HR')
        own.user = self.hr
        own.save()
        self.assertEqual(self.dismiss(own, client=hr).status_code, 403)
        self.assertEqual(self.dismiss(client=hr).status_code, 200)


class ArchiveIsReadOnlyTests(ArchiveTestCase):
    def test_other_systems_cannot_revive_or_change_the_employee(self):
        """TB топа олмаган ходимини is_deleted=false билан қайта синхронлайди (employees/upsert)."""
        self.dismiss()
        payload = {'tabel_number': self.employee.tabel_number, 'first_name': 'Бошқа', 'last_name': 'X', 'is_deleted': 'false', 'is_active': 'true'}

        upsert = self.client.post('/api/employees/upsert/', payload, format='multipart')
        update = self.client.patch(f'/api/employees/{self.employee.slug}/', payload, format='multipart')

        for response in (upsert, update):
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn('меҳнат шартномаси бекор қилинган', str(response.json()))
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.first_name, self.employee.is_deleted, self.employee.is_active), ('Ism', True, False))

    def test_an_employee_deleted_by_tb_is_not_archived_and_still_syncs(self):
        self.client.patch(f'/api/employees/{self.employee.slug}/', {'is_deleted': True}, format='json')
        self.assertEqual(self.client.get(REPORT_API).json()['count'], 0)
        self.assertEqual(self.client.get(REPORT_API, {'status': 'all'}).json()['count'], 0)

        response = self.client.post('/api/employees/upsert/', {'tabel_number': self.employee.tabel_number, 'is_deleted': 'false'}, format='multipart')

        self.assertEqual(response.status_code, 200, response.content)
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_deleted)

    def test_the_tabel_number_message_names_the_archive(self):
        self.dismiss()
        data = {'first_name': 'Янги', 'last_name': 'Ходим', 'tabel_number': self.employee.tabel_number}
        response = self.client.post('/api/employees/', data, format='json')
        self.assertEqual(response.json()['tabel_number'], ['Бу табель рақами архивдаги ходимга тегишли.'])

        live = self.make_employee('Слесарь')
        response = self.client.post('/api/employees/', {**data, 'tabel_number': live.tabel_number}, format='json')
        self.assertEqual(response.json()['tabel_number'], ['Бундай табель рақамли ходим аллақачон қўшилган.'])

    def test_documents_open_but_cannot_be_deleted(self):
        document = EmployeeDocument.objects.create(employee=self.employee, kind='passport', original_name='a.pdf', file='missing.pdf')
        url = f'/api/template/employees/{self.employee.pk}/documents/{document.pk}/'
        self.dismiss()

        with patch('django.db.models.fields.files.FieldFile.open', return_value=BytesIO(b'%PDF-1.4')):
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(EmployeeDocument.objects.filter(pk=document.pk).exists())


class ReportTests(ArchiveTestCase):
    """«Ҳисобот»: рўйхатдаги филтрлар + «Ҳолати» + давр (date_from/date_to, иккала кун ҳам киради)."""

    def setUp(self):
        super().setUp()
        self.gone = self.employee
        self.gone.date_of_employment = date(2020, 3, 1)
        self.gone.date_of_birth = date(1990, 1, 1)
        self.gone.save()
        self.gone_late = self.make_employee('Слесарь', self.other_department, date_of_employment=date(2021, 5, 5))
        self.dismiss()
        self.dismiss(self.gone_late, dismissal_date='25/12/2026', order_number='300')
        self.working = self.make_employee('Токарь', self.department, self.section, date_of_employment=date(2026, 12, 20))
        self.inactive = self.make_employee('Токарь', self.department, is_active=False)

    def found(self, **params):
        response = self.client.get(REPORT_API, params)
        self.assertEqual(response.status_code, 200, response.content)
        return [row['tabel_number'] for row in response.json()['results']]

    def tabels(self, *employees):
        return [employee.tabel_number for employee in employees]

    def test_status(self):
        self.assertEqual(self.found(), self.tabels(self.gone_late, self.gone))   # сукут — ишдан бўшатилганлар
        self.assertEqual(self.found(status='active'), self.tabels(self.working))
        self.assertEqual(self.found(status='inactive'), self.tabels(self.inactive))
        self.assertEqual(self.found(status='all'), self.tabels(self.gone_late, self.gone, self.working, self.inactive))
        self.assertEqual(self.client.get(REPORT_API, {'status': 'x'}).status_code, 400)

    def test_period_uses_the_date_of_the_chosen_status(self):
        self.assertEqual(self.found(date_from='20/12/2026', date_to='20/12/2026'), self.tabels(self.gone))
        self.assertEqual(self.found(date_from='21/12/2026'), self.tabels(self.gone_late))
        self.assertEqual(self.found(date_to='2026-12-24', date_from=''), self.tabels(self.gone))
        self.assertEqual(self.found(date_from='01/01/2020', date_to='31/12/2021'), [])   # бўшатилган сана, қабул қилинган эмас
        self.assertEqual(self.found(status='active', date_from='20/12/2026', date_to='20/12/2026'), self.tabels(self.working))
        self.assertEqual(self.found(status='active', date_to='19/12/2026'), [])
        self.assertEqual(self.found(status='inactive', date_from='01/01/2000'), [])   # қабул қилинган санаси йўқ
        # «Барчаси»: шу даврда қабул қилинган ёки бўшатилганлар
        self.assertEqual(self.found(status='all', date_from='20/12/2026', date_to='20/12/2026'), self.tabels(self.gone, self.working))
        self.assertEqual(self.found(status='all', date_from='01/03/2020', date_to='01/03/2020'), self.tabels(self.gone))
        for wrong in ('31/02/2026', 'abc'):
            self.assertEqual(self.client.get(REPORT_API, {'date_from': wrong}).status_code, 400)

    def test_the_list_filters_work_here_too(self):
        self.assertEqual(self.found(department_id=self.department.pk), self.tabels(self.gone))
        self.assertEqual(self.found(section_id=self.section.pk, status='all'), self.tabels(self.gone, self.working))
        self.assertEqual(self.found(tabel_number=self.gone_late.tabel_number), self.tabels(self.gone_late))
        self.assertEqual(self.found(max_age='40'), self.tabels(self.gone))
        self.assertEqual(self.found(phone='90 111'), self.tabels(self.gone))
        self.assertEqual(self.found(search='слесарь', date_to='24/12/2026'), [])

    def test_a_row_shows_both_dates_and_the_order(self):
        rows = {row['tabel_number']: row for row in self.client.get(REPORT_API, {'status': 'all'}).json()['results']}
        gone, working = rows[self.gone.tabel_number], rows[self.working.tabel_number]

        self.assertEqual((gone['is_dismissed'], gone['date_of_employment'], gone['dismissal_date'], gone['order_number'], gone['section_name']),
                         (True, '01/03/2020', '20/12/2026', '245-к', 'Юридик бўлим'))
        self.assertEqual((working['is_dismissed'], working['date_of_employment'], working['dismissal_date'], working['department_name'], working['section_name']),
                         (False, '20/12/2026', '', '1 цех', 'Юридик бўлим'))

    def test_the_number_of_queries_does_not_grow(self):
        self.found(status='all')   # кундаги биринчи сўров: таътилларни ҳам текширади (VacationMiddleware)
        with CaptureQueriesContext(connection) as before:
            self.found(status='all')
        for _ in range(3):
            self.make_employee('Токарь', self.department, self.section)
        with CaptureQueriesContext(connection) as after:
            self.found(status='all')
        self.assertEqual(len(after), len(before))

    def test_the_page_and_the_old_address(self):
        page = self.web.get('/report/').content.decode()

        for control in ('id="treeFilterControl"', 'id="globalSearchInput"', 'id="filterToggleButton"', 'id="tabelFilter"', 'id="statusFilter"',
                        'id="phoneFilter"', 'id="ageFilter"', 'id="dateFromFilter"', 'id="dateToFilter"', 'id="paginationTop"', 'imask.min.js'):
            self.assertIn(control, page)
        self.assertRegex(page, r'<a href="/report/" class="sidebar-link active">\s*<i [^>]*></i>\s*<span>Ҳисобот</span>')
        self.assertNotIn('Архив', page)
        self.assertEqual(self.web.get('/archive/')['Location'], '/report/')


class ArchivePageTests(ArchiveTestCase):
    def test_the_list_newest_first_and_search(self):
        second = self.make_employee('Слесарь', self.other_department, last_name_latin='Karimov')
        self.dismiss()
        self.dismiss(second, dismissal_date='25/12/2026', order_number='300')

        rows = self.client.get(REPORT_API).json()['results']
        self.assertEqual([row['tabel_number'] for row in rows], [second.tabel_number, self.employee.tabel_number])
        self.assertEqual(
            (rows[1]['dismissal_date'], rows[1]['order_number'], rows[1]['order_date'], rows[1]['department_name'], rows[1]['position']),
            ('20/12/2026', '245-к', '19/12/2026', '1 цех', 'Токарь'),
        )
        for search, found in (('245', self.employee), ('токарь 1 цех', self.employee), ('karimov', second), ('Familiya2', second)):
            rows = self.client.get(REPORT_API, {'search': search}).json()['results']
            self.assertEqual([row['tabel_number'] for row in rows], [found.tabel_number], search)

    def test_the_card_shows_everything_even_after_the_department_is_gone(self):
        self.dismiss()
        Department.objects.filter(pk=self.department.pk).delete()

        for lang in ('cyrl', 'latn'):
            self.web.cookies[LANG_COOKIE] = lang
            response = self.web.get(f'/archive/{self.employee.slug}/')
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            for text in ('20/12/2026', '245-к', '19/12/2026', '1 цех', 'Юридик бўлим', '+998 90 111 22 33'):
                self.assertIn(text, html)
            for control in (f'/{self.employee.slug}/edit/', f'/{self.employee.slug}/delete/', 'id="saveButton"', 'id="openDismissModalButton"', 'id="dismissModal"'):
                self.assertNotIn(control, html)

    def test_only_admin_and_hr_see_the_archive(self):
        self.dismiss()
        worker = Client(HTTP_HOST='192.168.101.6')
        worker.force_login(self.regular)
        for path in ('/report/', f'/archive/{self.employee.slug}/'):
            self.assertEqual(worker.get(path).status_code, 302)
            self.assertIn('/login/', Client(HTTP_HOST='192.168.101.6').get(path)['Location'])
        api = APIClient()
        api.force_authenticate(self.regular)
        self.assertEqual(api.get(REPORT_API).status_code, 403)
        self.assertEqual(self.web.get('/report/').status_code, 200)
        self.assertEqual(self.web.get(f'/archive/{self.make_employee("X").slug}/').status_code, 404)

    def test_the_list_trash_button_opens_the_same_modal(self):
        page = self.web.get('/employees/').content.decode()

        self.assertIn('id="dismissModal"', page)
        self.assertIn('onclick="openDismissModal(this.dataset)"', page)
        self.assertIn('imask.min.js', page)
        self.assertNotIn('/delete/', page)   # рўйхатдан ходимни бутунлай ўчириб бўлмайди
        self.assertNotIn('Саҳифадаги сақланмаган ўзгаришлар', page)   # бу огоҳлантириш фақат таҳрирлаш саҳифаси учун

    def test_the_button_is_only_on_the_edit_page(self):
        edit = self.web.get(f'/employees/{self.employee.slug}/edit/').content.decode()
        view = self.web.get(f'/employees/{self.employee.slug}/').content.decode()

        self.assertIn('id="openDismissModalButton"', edit)
        self.assertIn('id="dismissModal"', edit)
        self.assertNotIn('id="openDismissModalButton"', view)
        self.assertIn('<a href="/report/"', view)   # менюдаги «Ҳисобот»
