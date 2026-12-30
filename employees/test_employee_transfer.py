"""«Бошқа ишга ўтказиш» ва буйруқлар тарихи (2026-12-30): қабул қилиш, ўтказишлар ва бекор қилиш буйруқлари бир жойда."""
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from .latin import LANG_COOKIE
from .models import AuditLog, Employee, EmployeeReplacement, EmployeeTransfer, ROLE_USER, Section, UserProfile
from .orders import order_history
from .staff import collect_staff_stats
from .test_staff import StaffTestCase


class TransferTestCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.old = self.make_position('Токарь', 1, section=self.section)
        self.new_section = Section.objects.create(department=self.other_department, name='Навбатчи гуруҳ', name_latin='Navbatçi guruh')
        self.new = self.make_position('Электрик', 1, department=self.other_department, section=self.new_section)
        self.employee = self.make_employee(
            'Токарь', self.department, self.section, position_latin='Tokar', staff_position=self.old,
            date_of_employment=date(2020, 1, 15), hire_order_number='1-к', hire_order_date=date(2020, 1, 14),
        )

    def transfer(self, employee=None, client=None, **data):
        payload = {
            'department_id': self.other_department.pk, 'section_id': self.new_section.pk, 'staff_position_id': self.new.pk,
            'order_number': ' 77-к ', 'order_date': '20/12/2026', **data,
        }
        payload = {key: value for key, value in payload.items() if value is not None}
        with patch('employees.archive_views.timezone.localdate', return_value=date(2026, 12, 30)):
            return (client or self.client).post(f'/api/template/employees/{(employee or self.employee).pk}/transfer/', payload, format='multipart')

    def assertRefused(self, response, text):
        """400, ходим ўз жойида қолади ва тарихга ҳеч нарса ёзилмайди."""
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(text, str(response.json()))
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.section_id, self.employee.position), (self.section.pk, 'Токарь'))
        self.assertFalse(EmployeeTransfer.objects.exists())

    def html(self, path, user=None, latin=False):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(user or self.admin)
        if latin:
            web.cookies[LANG_COOKIE] = 'latn'
        response = web.get(path)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class TransferTests(TransferTestCase):
    def test_the_employee_moves_and_the_order_is_recorded(self):
        self.employee.refresh_from_db()
        before = {field.name: getattr(self.employee, field.name) for field in Employee._meta.concrete_fields}
        response = self.transfer()

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['data'], {'slug': self.employee.slug})
        self.employee.refresh_from_db()
        changed = {name: getattr(self.employee, name) for name, value in before.items() if getattr(self.employee, name) != value}
        changed.pop('updated_at')
        self.assertEqual(changed, {
            'department': self.other_department, 'section': self.new_section, 'position': 'Электрик', 'position_latin': '',
            'staff_position': self.new, 'date_of_change_position': date(2026, 12, 20),
        })
        stats = collect_staff_stats()
        self.assertEqual((stats.occupied_for(self.old), stats.occupied_for(self.new)), (0, 1))
        record = EmployeeTransfer.objects.get()
        self.assertEqual((record.order_number, record.order_date, record.transferred_by_username), ('77-к', date(2026, 12, 20), 'staff_admin'))
        self.assertEqual(
            (record.from_department_name, record.from_section_name, record.from_position, record.from_position_latin),
            ('1 цех', 'Юридик бўлим', 'Токарь', 'Tokar'),
        )
        self.assertEqual(
            (record.to_department_name, record.to_section_name, record.to_section_name_latin, record.to_position),
            ('2 цех', 'Навбатчи гуруҳ', 'Navbatçi guruh', 'Электрик'),
        )

    def test_no_vacancy_is_refused_until_a_place_is_opened(self):
        self.make_employee('Электрик', self.other_department, self.new_section)
        self.assertRefused(self.transfer(), 'Олдин штат очинг')
        self.new.staff_count = 2
        self.new.save()
        self.assertEqual(self.transfer().status_code, 200)

    def test_an_apprentice_needs_no_vacancy(self):
        self.make_employee('Электрик', self.other_department, self.new_section)
        self.assertEqual(self.transfer(position_suffix='шогирди').status_code, 200)
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.position, self.employee.staff_position), ('Электрик шогирди', None))
        self.assertEqual(EmployeeTransfer.objects.get().to_position, 'Электрик шогирди')

    def test_sections_without_staff_take_the_position_as_text(self):
        extra = Section.objects.create(department=self.other_department, name='Св.шт.')
        self.make_employee('Мастер', self.other_department, extra, position_latin='Master')

        self.assertRefused(self.transfer(section_id=extra.pk, staff_position_id=None), 'Янги лавозимни киритинг')
        self.assertEqual(self.transfer(section_id=extra.pk, staff_position_id=None, position=' Мастер  ').status_code, 200)
        self.employee.refresh_from_db()
        self.assertEqual(
            (self.employee.section, self.employee.position, self.employee.position_latin, self.employee.staff_position),
            (extra, 'Мастер', 'Master', None),   # эски лавозимнинг лотинчаси («Tokar») ёпишиб қолмайди
        )

    def test_wrong_requests_change_nothing(self):
        tomorrow = (date(2026, 12, 30) + timedelta(days=1)).strftime('%d/%m/%Y')
        for data, text in (
            ({'department_id': None}, 'Янги цехни танланг'),
            ({'staff_position_id': None}, 'Янги лавозимни танланг'),
            ({'staff_position_id': None, 'position': 'Электрик'}, 'Янги лавозимни танланг'),   # матн билан жой текширувини четлаб ўтиб бўлмайди
            ({'section_id': self.section.pk}, 'Бўлим танланган цехга тегишли эмас'),
            ({'staff_position_id': self.old.pk}, 'штатига тегишли эмас'),
            ({'order_number': '  '}, 'Буйруқ рақамини киритинг'),
            ({'order_date': ''}, 'Санани'),
            ({'order_date': tomorrow}, 'келажакда'),
            ({'order_date': '14/01/2020'}, 'Ишга қабул қилинган санадан (15/01/2020)'),
            ({'department_id': self.department.pk, 'section_id': self.section.pk, 'staff_position_id': self.old.pk}, 'ҳозир ҳам шу цех'),
        ):
            with self.subTest(data=data):
                self.assertRefused(self.transfer(**data), text)

    def test_only_admin_and_hr_and_only_working_employees(self):
        self.client.force_authenticate(user=self.regular)
        self.assertEqual(self.transfer().status_code, 403)
        self.client.force_authenticate(user=None)
        self.assertIn(self.transfer().status_code, (401, 403))
        self.client.force_authenticate(user=self.hr)
        self.assertEqual(self.transfer().status_code, 200)
        Employee.objects.filter(pk=self.employee.pk).update(is_deleted=True)
        self.assertEqual(self.transfer().status_code, 404)

    def test_replacements_end_only_when_the_department_changes(self):
        colleague = self.make_employee('Слесарь', self.department, self.section)
        inside = self.make_position('Слесарь', 2, section=self.section)
        EmployeeReplacement.objects.create(employee=colleague, substitute=self.employee)

        same_department = {'department_id': self.department.pk, 'section_id': self.section.pk, 'staff_position_id': inside.pk}
        self.assertEqual(self.transfer(**same_department).status_code, 200)
        self.assertTrue(EmployeeReplacement.objects.exists())
        self.assertEqual(self.transfer().status_code, 200)
        self.assertFalse(EmployeeReplacement.objects.exists())


class GradeTests(TransferTestCase):
    """Даража (разряд) карточкада эмас, фақат шу буйруқ билан ўзгаради: иш жойи билан бирга ёки алоҳида."""

    def setUp(self):
        super().setUp()
        self.employee.grade = '4'
        self.employee.date_of_change_position = date(2024, 5, 1)
        self.employee.save()
        self.same_place = {'department_id': self.department.pk, 'section_id': self.section.pk, 'staff_position_id': self.old.pk}

    def grades(self):
        self.employee.refresh_from_db()
        record = EmployeeTransfer.objects.latest('id')
        return self.employee.grade, record.from_grade, record.to_grade

    def test_it_changes_together_with_the_place(self):
        self.assertEqual(self.transfer(grade=' 05* ').status_code, 200)
        self.assertEqual(self.grades(), ('5*', '4', '5*'))
        self.assertFalse(EmployeeTransfer.objects.get().is_grade_only)

    def test_it_stays_when_it_is_not_sent_and_can_be_removed(self):
        self.assertEqual(self.transfer().status_code, 200)
        self.assertEqual(self.grades(), ('4', '4', '4'))
        self.assertEqual(self.transfer(**self.same_place, grade='').status_code, 200)
        self.assertEqual(self.grades(), (None, '4', ''))

    def test_only_the_grade_changes_by_an_order(self):
        response = self.transfer(**self.same_place, grade='5')
        self.assertEqual((response.status_code, response.json().get('message')), (200, 'Ходимнинг даражаси ўзгартирилди'))
        self.assertEqual(self.grades(), ('5', '4', '5'))
        self.assertEqual((self.employee.staff_position, self.employee.position, self.employee.position_latin), (self.old, 'Токарь', 'Tokar'))
        self.assertEqual(self.employee.date_of_change_position, date(2024, 5, 1))   # лавозими ўзгармади
        self.assertEqual(AuditLog.objects.filter(action='transfer').count(), 1)

        history = self.html(f'/employees/{self.employee.slug}/')
        self.assertIn('Даражаси ўзгартирилган', history)
        self.assertNotIn('Бошқа ишга ўтказилган', history)

    def test_nothing_new_or_a_wrong_grade_is_refused(self):
        self.assertRefused(self.transfer(**self.same_place, grade='4'), 'ёки даражасини ўзгартиринг')
        self.assertRefused(self.transfer(grade='123'), 'Даража 1–2 хонали рақам')
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.grade, '4')

    def test_the_window_shows_the_current_grade(self):
        page = self.html(f'/employees/{self.employee.slug}/edit/')
        self.assertRegex(page, r'<input type="text" id="transfer_grade" value="4"')
        self.assertRegex(page, r'<input type="text" id="grade" value="4"[^>]* disabled>')


class OrderHistoryTests(TransferTestCase):
    def dismiss(self):
        today = timezone.localdate().strftime('%d/%m/%Y')
        response = self.client.post(f'/api/template/employees/{self.employee.pk}/dismiss/', {
            'dismissal_date': today, 'order_number': '99-к', 'order_date': today,
        }, format='json')
        self.assertEqual(response.status_code, 200, response.content)

    def test_all_orders_are_kept_newest_first(self):
        self.transfer()
        back = {'department_id': self.department.pk, 'section_id': self.section.pk, 'staff_position_id': self.old.pk}
        self.assertEqual(self.transfer(order_number='78-к', **back).status_code, 200)
        self.dismiss()

        self.employee.refresh_from_db()
        history = order_history(self.employee, self.employee.archive_record)
        self.assertEqual([event['order_number'] for event in history], ['99-к', '78-к', '77-к', '1-к'])
        self.assertEqual([event['kind'] for event in history], ['dismissal', 'transfer', 'transfer', 'hire'])
        page = self.html(f'/archive/{self.employee.slug}/')
        places = [page.index(f'№ {number}') for number in ('99-к', '78-к', '77-к', '1-к')]
        self.assertEqual(places, sorted(places))
        self.assertNotIn('id="openTransferModalButton"', page)   # архивда фақат «Қайта ишга қабул қилиш»

    def test_names_stay_as_they_were_on_the_order(self):
        self.transfer()
        self.old.delete()
        self.section.delete()
        self.department.name = 'Янги ном'
        self.department.save()
        self.assertIn('Юридик бўлим', self.html(f'/employees/{self.employee.slug}/'))

    def test_history_and_the_button_on_the_pages(self):
        view, edit = (self.html(f'/employees/{self.employee.slug}/{page}') for page in ('', 'edit/'))
        for page in (view, edit):
            self.assertIn('id="orderHistoryModal"', page)
            self.assertIn('№ 1-к', page)
        self.assertNotIn('id="transferModal"', view)
        for text in ('id="openTransferModalButton"', 'id="transfer_staff_position_id"', "const TRANSFER_ACTION = 'transfer';"):
            self.assertIn(text, edit)

    def test_an_employee_without_orders_has_a_history_too(self):
        employee = self.make_employee('Токарь', self.department, self.section)
        self.assertIn('Буйруқ киритилмаган', self.html(f'/employees/{employee.slug}/'))

    def test_plain_user_and_the_api_do_not_get_it(self):
        self.transfer()
        worker = User.objects.create_user(username='worker', password='secret123')
        UserProfile.objects.create(user=worker, role=ROLE_USER)
        Employee.objects.filter(pk=self.employee.pk).update(user=worker)

        own_card = self.html(f'/employees/{self.employee.slug}/', worker)
        self.assertNotIn('orderHistory', own_card)
        self.assertNotIn('77-к', own_card)
        self.assertNotIn('77-к', self.client.get(f'/api/employees/{self.employee.slug}/').content.decode())

    def test_latin_page_knows_the_latin_names_of_old_places(self):
        self.transfer()
        page = self.html(f'/employees/{self.employee.slug}/', latin=True)
        self.assertRegex(page, r'Navbat(ç|\\u00e7)i guruh')
        self.assertIn('Tokar', page)   # олдинги лавозимнинг лотинчаси (ҳозиргиси — «Электрик»)
