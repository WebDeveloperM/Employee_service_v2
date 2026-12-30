"""«Амаллар тарихи» (2026-12-30): тизимда ким нима қилгани ўзи ёзиб борилади; фақат администратор кўради."""
from datetime import date, datetime
from io import BytesIO
from unittest.mock import patch

import openpyxl
from django.contrib.auth.models import AnonymousUser, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import Client, RequestFactory, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import audit, timekeepers
from .models import AuditLog, Department, Employee, EmployeeReplacement, ROLE_USER, Section, UserProfile
from .test_staff import StaffTestCase

API = '/api/template/audit/'
KEY = 'audit-test-key'


class AuditTestCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.position = self.make_position('Токарь', 2, section=self.section)
        self.employee = self.make_employee('Токарь', self.department, self.section, staff_position=self.position)
        self.url = f'/api/employees/{self.employee.slug}/'
        AuditLog.objects.all().delete()

    def entry(self):
        """Ягона ёзув (битта амал — битта қатор)."""
        entries = list(AuditLog.objects.all())
        self.assertEqual(len(entries), 1, [(str(item), item.changes) for item in entries])
        return entries[0]

    def changes(self, entry=None):
        return {item['field']: (item['old'], item['new']) for item in (entry or self.entry()).changes}


class RecordingTests(AuditTestCase):
    def test_who_what_and_both_values(self):
        self.client.force_authenticate(user=self.hr)
        response = self.client.patch(self.url, {
            'phone_number_1': '+998 90 111 22 33', 'gender': 'M', 'date_of_birth': '01/02/1990', 'first_name': 'Олим', 'last_name': 'Familiya1',
        }, format='json', HTTP_X_REAL_IP='10.0.0.7')
        self.assertEqual(response.status_code, 200, response.content)

        entry = self.entry()
        self.assertEqual((entry.username, entry.role, entry.ip, entry.action, entry.object_type, entry.object_id),
                         ('staff_hr', 'hr', '10.0.0.7', 'update', 'employee', self.employee.pk))
        self.assertEqual(entry.object_name, 'Familiya1 Олим · T-1')
        self.assertEqual(self.changes(entry), {
            'Телефон 1': ('', '+998 90 111 22 33'), 'Жинси': ('', 'Эркак'), 'Туғилган сана': ('', '01/02/1990'), 'Исм': ('Ism', 'Олим'),
        })

    def test_saving_without_changes_writes_nothing(self):
        self.assertEqual(self.client.patch(self.url, {'first_name': 'Ism', 'position': 'Токарь', 'grade': ''}, format='json').status_code, 200)
        self.assertFalse(AuditLog.objects.exists())

    def test_passwords_are_never_written(self):
        response = self.client.patch(self.url, {'login': 'worker1', 'password': 'Juda-Maxfiy-77', 'password_confirm': 'Juda-Maxfiy-77'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.changes()['Логин'], ('', 'worker1'))
        self.assertIn('Парол', self.changes())
        AuditLog.objects.all().delete()

        self.assertEqual(self.client.patch(self.url, {'password': 'Boshqa-Maxfiy-88', 'password_confirm': 'Boshqa-Maxfiy-88'}, format='json').status_code, 200)
        self.assertEqual(self.changes(), {'Парол': ('', 'ўзгартирилди')})
        self.employee.refresh_from_db()
        for secret in ('Maxfiy', self.employee.password_hash, self.employee.user.password):
            self.assertNotIn(secret, str(self.entry().changes))

    def test_a_new_employee_with_a_login_is_one_entry(self):
        response = self.client.post('/api/template/employees/', {
            'first_name': 'Олим', 'last_name': 'Каримов', 'tabel_number': 'N-1', 'department_id': self.department.pk,
            'login': 'olim', 'password': 'Juda-Maxfiy-77', 'password_confirm': 'Juda-Maxfiy-77', 'date_of_employment': '20/12/2026',
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)

        entry = self.entry()
        self.assertEqual((entry.action, entry.object_type, entry.object_name), ('create', 'employee', 'Каримов Олим · N-1'))
        changes = self.changes(entry)
        self.assertEqual((changes['Цех'], changes['Логин'], changes['Табель рақами']), (('', '1 цех'), ('', 'olim'), ('', 'N-1')))
        self.assertNotIn('Ўчирилган', changes)   # сукут қийматлар ёзилмайди

    def test_orders_have_their_own_action(self):
        other = self.make_position('Слесарь', 1, section=self.section)
        AuditLog.objects.all().delete()
        order = {'order_number': '5-к', 'order_date': '20/12/2026'}
        place = {'department_id': self.department.pk, 'section_id': self.section.pk, 'staff_position_id': other.pk}
        with patch('employees.archive_views.timezone.localdate', return_value=date(2026, 12, 30)):
            for action, data in (
                ('transfer', {**order, **place}),
                ('dismiss', {**order, 'dismissal_date': '21/12/2026'}),
                ('rehire', {**order, **place, 'date_of_employment': '22/12/2026'}),
            ):
                with self.subTest(action=action):
                    AuditLog.objects.all().delete()
                    response = self.client.post(f'/api/template/employees/{self.employee.pk}/{action}/', data, format='json')
                    self.assertEqual(response.status_code, 200, response.content)
                    entry = self.entry()
                    self.assertEqual((entry.action, entry.object_id), (action, self.employee.pk))
                    self.assertNotIn('Ўчирилган', self.changes(entry))
                    if action == 'transfer':
                        self.assertEqual(self.changes(entry)['Лавозим'], ('Токарь', 'Слесарь'))
                        self.assertNotIn('Штат лавозими', self.changes(entry))
                    if action != 'rehire':
                        self.assertEqual(self.changes(entry)['Буйруқ рақами'], ('', '5-к'))
                    else:
                        self.assertEqual(self.changes(entry)['Ишга қабул қилиш буйруғи рақами'], ('', '5-к'))

    def test_a_deleted_employee_leaves_the_name_and_the_values(self):
        user = User.objects.create_user(username='gone', password='secret123')
        UserProfile.objects.create(user=user, role=ROLE_USER)
        Employee.objects.filter(pk=self.employee.pk).update(user=user, login='gone')
        AuditLog.objects.all().delete()

        self.assertEqual(self.client.delete(f'/api/template/employees/{self.employee.pk}/').status_code, 204)

        entry = self.entry()   # ҳисоби ҳам ўчди, лекин бу битта амал
        self.assertEqual((entry.action, entry.object_name), ('delete', 'Familiya1 Ism · T-1'))
        self.assertEqual(self.changes(entry)['Лавозим'], ('Токарь', ''))
        row = self.client.get(API).json()['results'][0]
        self.assertEqual((row['object_name'], row['url']), ('Familiya1 Ism · T-1', ''))

    def test_directories_and_the_staff_table(self):
        created = self.client.post('/api/template/departments/', {'name': '3 цех', 'boss_full_name': 'Янги Р.'}, format='json')
        self.assertEqual(created.status_code, 201, created.content)
        department = Department.objects.get(name='3 цех')
        self.assertEqual(self.client.patch(f'/api/template/departments/{department.pk}/', {'boss_full_name': 'Бошқа Р.'}, format='json').status_code, 200)
        self.client.patch(f'/api/template/staff/positions/{self.position.pk}/', {'staff_count': 4}, format='json')
        self.assertIn(self.client.delete(f'/api/template/departments/{department.pk}/').status_code, (200, 204))

        entries = list(AuditLog.objects.order_by('id'))
        self.assertEqual([(entry.object_type, entry.action) for entry in entries], [
            ('department', 'create'), ('department', 'update'), ('staff_position', 'update'), ('department', 'delete'),
        ])
        self.assertEqual(list(self.changes(entries[1]).values()), [('Янги Р.', 'Бошқа Р.')])
        self.assertEqual(entries[2].object_name, 'Токарь (1 цех / Юридик бўлим)')
        self.assertEqual(list(self.changes(entries[2]).values()), [('2', '4')])

    def test_assigning_on_the_staff_page_is_recorded_for_the_employee(self):
        worker = self.make_employee('', self.other_department)
        AuditLog.objects.all().delete()
        response = self.client.post(f'/api/template/staff/positions/{self.position.pk}/employees/', {'employee_id': worker.pk, 'staff_rate': '0.5'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        changes = self.changes()
        self.assertEqual((changes['Цех'], changes['Лавозим'], changes['Ставка улуши']), (('2 цех', '1 цех'), ('', 'Токарь'), ('1', '0,5')))

    def test_substitute_and_timekeeper(self):
        colleague = self.make_employee('Слесарь', self.department, self.section)
        AuditLog.objects.all().delete()
        response = self.client.patch(self.url, {'work_status': 'vacation', 'replacement_employee_id': colleague.pk}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.changes(), {'Иш ҳолати': ('', 'Меҳнат таътилида'), 'Ўринбосар': ('', 'Familiya2 Ism · T-2')})
        AuditLog.objects.all().delete()

        EmployeeReplacement.objects.all().delete()
        timekeepers.assign_timekeeper(self.department, self.employee)
        self.assertEqual([self.changes(item) for item in AuditLog.objects.order_by('id')], [
            {'Ўринбосар': ('Familiya2 Ism · T-2', '')}, {'Табелчи (цех)': ('', '1 цех')},
        ])
        self.assertEqual({item.role for item in AuditLog.objects.all()}, {'system'})   # сўровсиз: серверда бажарилган

    def test_a_role_change_is_recorded(self):
        profile = self.regular.profile
        response = self.client.patch(f'/api/template/users/{profile.pk}/', {'role': 'hr', 'face_id_login_enabled': False}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        entry = self.entry()
        self.assertEqual((entry.object_type, entry.object_name), ('user', 'staff_user'))
        self.assertEqual(self.changes(entry), {'Рол': ('Фойдаланувчи', 'HR менежер'), 'Face ID орқали кириш': ('Ҳа', 'Йўқ')})

    def test_a_cancelled_action_is_not_recorded(self):
        other = self.make_employee('Слесарь', self.department)
        AuditLog.objects.all().delete()
        with self.assertRaises(RuntimeError), transaction.atomic():
            other.grade = '5'
            other.save()
            raise RuntimeError
        self.assertFalse(AuditLog.objects.exists())

    def test_an_entry_lost_with_a_savepoint_is_written_again(self):
        """Excel импортдаги каби: битта қадам бекор бўлади, кейингиси сақланади."""
        request = RequestFactory().get('/')
        request.user = self.admin

        def view(_request):
            try:
                with transaction.atomic():
                    self.employee.grade = '5'
                    self.employee.save()
                    raise RuntimeError
            except RuntimeError:
                self.employee.refresh_from_db()
            self.employee.height = '180'
            self.employee.save()
            self.employee.height = '181'
            self.employee.save()

        audit.AuditMiddleware(view)(request)
        self.assertEqual(self.changes(), {'Бўйи': ('', '181')})

    def test_excel_import_is_marked(self):
        response = self.client.post('/api/template/employees/import-excel/', {'rows': [
            {'Табель рақами': f'X-{number}', 'Исм': 'Олим', 'Фамилия': 'Каримов', 'Цех': '1 цех'} for number in range(2)
        ]}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(sorted(AuditLog.objects.values_list('object_name', 'action', 'note')), [
            ('Каримов Олим · X-0', 'create', 'Excel импорт'), ('Каримов Олим · X-1', 'create', 'Excel импорт'),
        ])

    def test_latin_import_writes_every_changed_employee(self):
        workbook = openpyxl.Workbook()
        workbook.active.append(['Табель рақами', 'Исм (лотин)'])
        workbook.active.append(['T-1', 'Olim'])
        buffer = BytesIO()
        workbook.save(buffer)
        for dry_run, count in (('true', 0), ('false', 1)):
            file = SimpleUploadedFile('latin.xlsx', buffer.getvalue())
            response = self.client.post('/api/template/employees/import-latin/', {'excel_file': file, 'dry_run': dry_run})
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(AuditLog.objects.count(), count)
        entry = self.entry()
        self.assertEqual((entry.username, entry.note, self.changes(entry)), ('staff_admin', 'Excel импорт (лотинча)', {'Исм (лотин)': ('', 'Olim')}))

    def test_exports_are_recorded_once(self):
        self.client.get('/api/template/employees/?page=1')
        self.assertFalse(AuditLog.objects.exists())
        for page in (1, 2):
            self.client.get(f'/api/template/employees/?export=1&page_size=1&page={page}')
        self.assertEqual((self.entry().action, self.entry().object_name), ('export', 'Ходимлар рўйхати'))
        self.assertEqual(self.client.get('/api/template/staff/export/').status_code, 200)
        self.assertEqual(AuditLog.objects.filter(action='export').count(), 2)


@override_settings(EMPLOYEE_SERVICE_API_KEYS=[KEY])
class ServiceKeyTests(AuditTestCase):
    def setUp(self):
        super().setUp()
        self.service = APIClient()
        self.service.credentials(HTTP_X_EMPLOYEE_SERVICE_KEY=KEY)

    def test_tb_changes_are_marked_as_another_system(self):
        self.assertEqual(self.service.patch(self.url, {'shoe_size': '43'}, format='json').status_code, 200)
        entry = self.entry()
        self.assertEqual((entry.role, entry.username, self.changes(entry)), ('service', '', {'Оёқ кийим': ('', '43')}))

    def test_docflow_changes_name_the_timekeeper(self):
        timekeepers.assign_timekeeper(self.department, self.employee)
        worker = self.make_employee('Слесарь', self.department, self.section)
        AuditLog.objects.all().delete()
        response = self.service.patch(f'/api/v1/timekeeper/{self.employee.tabel_number}/employees/{worker.tabel_number}/', {'grade': '4'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((self.entry().role, self.entry().user_name), ('service', 'Табелчи: T-1'))


class LoginTests(AuditTestCase):
    def setUp(self):
        super().setUp()
        self.web = Client(HTTP_HOST='192.168.101.6')

    def login(self, username, password):
        return self.web.post('/login/', {'username': username, 'password': password})

    def test_login_and_logout(self):
        self.login('staff_user', 'secret123')
        self.web.post('/logout/')
        self.assertEqual(list(AuditLog.objects.order_by('id').values_list('action', 'username', 'role')),
                         [('login', 'staff_user', 'user'), ('logout', 'staff_user', 'user')])

    def test_a_wrong_password_never_stores_what_was_typed(self):
        self.login('staff_user', 'Notogri-1')
        self.login('Parolim-Loginda', 'x')
        rows = list(AuditLog.objects.order_by('id'))
        self.assertEqual([(row.action, row.username, row.object_name) for row in rows],
                         [('login_failed', 'staff_user', 'staff_user'), ('login_failed', '', 'Номаълум логин')])
        self.assertNotIn('Parolim', str(list(AuditLog.objects.values())))

    def test_a_hash_upgraded_by_django_is_not_a_password_change(self):
        with self.settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher', 'django.contrib.auth.hashers.PBKDF2PasswordHasher',
                                             'django.contrib.auth.hashers.MD5PasswordHasher']):
            self.login('staff_user', 'secret123')
        self.assertEqual(self.entry().action, 'login')


class AuditPageTests(AuditTestCase):
    def add(self, **fields):
        moment = fields.pop('moment', None)
        entry = AuditLog.objects.create(**{'action': 'update', 'object_type': 'employee', 'role': 'admin', 'username': 'staff_admin', **fields})
        if moment:
            AuditLog.objects.filter(pk=entry.pk).update(created_at=timezone.make_aware(moment))
        return entry

    def ids(self, query=''):
        response = self.client.get(f'{API}?{query}')
        self.assertEqual(response.status_code, 200, response.content)
        return [row['id'] for row in response.json()['results']]

    def test_only_an_admin_or_a_superuser_sees_it(self):
        superuser = User.objects.create_superuser(username='root', password='secret123')   # профили (роли) йўқ
        for user, allowed in ((self.admin, True), (superuser, True), (self.hr, False), (self.regular, False)):
            with self.subTest(user=user.username):
                self.client.force_authenticate(user=user)
                self.assertEqual(self.client.get(API).status_code, 200 if allowed else 403)
                web = Client(HTTP_HOST='192.168.101.6')
                web.force_login(user)
                self.assertEqual(web.get('/settings/audit/').status_code, 200 if allowed else 302)
                if user is not self.regular:
                    self.assertEqual('href="/settings/audit/"' in web.get('/report/').content.decode(), allowed)
        self.client.force_authenticate(user=AnonymousUser())
        self.assertIn(self.client.get(API).status_code, (401, 403))

    def test_it_is_read_only(self):
        entry = self.add()
        for method in ('post', 'put', 'patch', 'delete'):
            self.assertEqual(getattr(self.client, method)(API, {}, format='json').status_code, 405)
            self.assertIn(getattr(self.client, method)(f'{API}{entry.pk}/', {}, format='json').status_code, (404, 405))

    def test_filters(self):
        by_admin = self.add(object_name='Каримов Олим · 100', moment=datetime(2026, 12, 1, 0, 0))
        by_hr = self.add(role='hr', username='staff_hr', action='create', moment=datetime(2026, 12, 2, 23, 59, 59))
        by_user = self.add(role='user', username='staff_user', action='login', object_type='user', moment=datetime(2026, 12, 3))
        by_tb = self.add(role='service', username='')

        self.assertEqual(self.ids(), [by_tb.pk, by_user.pk, by_hr.pk, by_admin.pk])   # охиргиси биринчи
        for query, expected in (
            ('role=admin', [by_admin]), ('role=hr', [by_hr]), ('role=staff', [by_hr, by_admin]), ('role=service', [by_tb]),
            ('username=staff_hr', [by_hr]), ('action=login', [by_user]), ('object_type=user', [by_user]),
            ('date_from=01/12/2026&date_to=02/12/2026', [by_hr, by_admin]), ('date_from=03/12/2026&date_to=03/12/2026', [by_user]),
            ('search=каримов 100', [by_admin]), ('role=&search=&action=', [by_tb, by_user, by_hr, by_admin]),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.ids(query), [entry.pk for entry in expected])
        for query in ('role=boss', 'date_from=31/02/2026', 'action=x'):
            self.assertEqual(self.client.get(f'{API}?{query}').status_code, 400, query)

    def test_links_go_to_the_card_or_the_archive_card(self):
        self.add(object_id=self.employee.pk)
        self.assertEqual(self.client.get(API).json()['results'][0]['url'], f'/employees/{self.employee.slug}/')

    def test_the_page_offers_admin_and_hr_users(self):
        self.add(username='staff_hr', role='hr', user_name='Каримова Нодира')
        self.add(username='staff_user', role='user')
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(self.admin)
        page = web.get('/settings/audit/').content.decode()
        self.assertIn('<option value="staff_hr" data-no-translit>staff_hr — Каримова Нодира</option>', page)
        self.assertNotIn('<option value="staff_user"', page)
        for text in ('id="roleFilter"', '<option value="staff">Администратор ва HR</option>', '<option value="hr">HR менежер</option>',
                     'id="dateFromFilter"', 'id="dateToFilter"'):
            self.assertIn(text, page)
