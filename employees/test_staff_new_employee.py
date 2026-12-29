"""«Штат» саҳифаси, «Ходимлар» ойнаси: «Янги ходим» тугмаси (2026-12-16).

Тугма «Ходим қўшиш» саҳифасини ?staff_position=<id> билан очади: лавозим, цех, бўлим ва цех раҳбари тўлдирилган туради.
Сақланганда ходим айнан шу штат қаторига бириктирилади (бир хил номли қаторлар бўлса ҳам ўзи қўшилган қаторда туради).
"""
import json
import re

from django.conf import settings
from django.test import Client

from .latin import LANG_COOKIE
from .models import Employee, Section
from .staff import employees_of_position
from .test_staff import POSITIONS_URL, StaffTestCase


CREATE_PAGE = '/employees/create/'
EMPLOYEES_API = '/api/employees/'


def template_source(name):
    return (settings.BASE_DIR / 'employees' / 'templates' / name).read_text(encoding='utf-8').replace('\r\n', '\n')


class NewEmployeeFromStaffTestCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.web = Client(HTTP_HOST='192.168.101.6')
        self.web.force_login(self.admin)

    def page(self, query='', lang='cyrl'):
        self.web.cookies[LANG_COOKIE] = lang
        response = self.web.get(CREATE_PAGE + query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def prefill(self, html):
        match = re.search(r'<script id="staffPrefill" type="application/json">(.*?)</script>', html, re.S)
        return json.loads(match.group(1)) if match else None

    def create(self, **data):
        self.employee_seq += 1
        payload = {
            'first_name': 'Янги', 'last_name': f'Ходим{self.employee_seq}', 'tabel_number': f'N-{self.employee_seq}',
            'gender': 'M', 'department_id': self.department.pk,
            # Саҳифа ҳам юборади: multipart'да юборилмаган boolean DRF'да False бўлиб қолади.
            'is_active': 'true', 'requires_face_id_checkout': 'true', **data,
        }
        response = self.client.post(EMPLOYEES_API, payload, format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        return Employee.objects.get(tabel_number=payload['tabel_number'])


class CreatePagePrefillTests(NewEmployeeFromStaffTestCase):
    def test_the_page_gets_the_position_unit_and_name(self):
        position = self.make_position('Бош муҳандис', section=self.section)
        position.name_latin = 'Boş muhandis'
        position.save()

        data = self.prefill(self.page(f'?staff_position={position.pk}'))

        self.assertEqual(data, {
            'staff_position_id': position.pk,
            'department_id': self.department.pk,
            'section_id': self.section.pk,
            'position': 'Бош муҳандис',
            'position_latin': 'Boş muhandis',
        })

    def test_a_department_position_has_no_section_and_its_latin_comes_from_employees(self):
        position = self.make_position('Слесарь')   # лотинчаси киритилмаган — шу номли ходимдагиси (staff_position_latin)
        self.make_employee('Слесарь', department=self.other_department, position_latin='Slesar')

        data = self.prefill(self.page(f'?staff_position={position.pk}', lang='latn'))

        self.assertEqual((data['section_id'], data['position'], data['position_latin']), (None, 'Слесарь', 'Slesar'))

    def test_without_a_known_position_the_page_is_the_usual_empty_one(self):
        apprentices = Section.objects.create(department=self.department, name='Шогиртлар')   # штат ажратилмайди
        no_staff = self.make_position('Шогирт', section=apprentices)
        for query in ('', '?staff_position=', '?staff_position=abc', '?staff_position=999999', f'?staff_position={no_staff.pk}'):
            with self.subTest(query=query):
                html = self.page(query)
                self.assertIsNone(self.prefill(html))
                self.assertIn('id="employeeCreateForm"', html)

    def test_the_page_fills_the_form_and_sends_the_staff_row(self):
        source = template_source('employee_create.html')
        for snippet in (
            "document.getElementById('department_id').value = String(staffPrefill.department_id);",
            'refreshSectionOptions(staffPrefill && staffPrefill.section_id ? staffPrefill.section_id : \'\');',
            "document.getElementById('position').value = staffPrefill.position;",
            "positionLatin.value = staffPrefill.position_latin || '';",
            "formData.append('staff_position_id', String(staffPrefill.staff_position_id));",
        ):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, source)

    def test_the_staff_modal_has_the_new_employee_link(self):
        source = template_source('staff.html')
        link = source[source.index('id="employeeCreateLink"'):source.index('Янги ходим\n')]
        self.assertIn('target="_blank"', link)
        self.assertIn("'/employees/create/?staff_position=' + encodeURIComponent(item.id)", source)
        self.assertIn('function syncEmployeeCreateLink()', source)   # бўш иш ўрни йўқ — тугма ўчиқ
        self.assertIn("document.addEventListener('visibilitychange'", source)   # қайтилганда рўйхат янгиланади
        # «Қидириш» тугмасининг ёнида (ойнадаги табель рақами бўйича қидириш панели ичида).
        panel = source[source.index('id="employeeAddPanel"'):source.index('id="employeeAddNote"')]
        self.assertLess(panel.index('Қидириш'), panel.index('id="employeeCreateLink"'))


class CreateBindsToTheStaffRowTests(NewEmployeeFromStaffTestCase):
    def test_the_new_employee_lands_in_the_row_they_came_from(self):
        first = self.make_position('Слесарь', section=self.section)
        second = self.make_position('Слесарь', section=self.section)
        older = self.make_employee('Слесарь', department=self.department, section=self.section)   # бириктирилмаган — 1-қаторда

        employee = self.create(section_id=self.section.pk, position='Слесарь', staff_position_id=second.pk)

        self.assertEqual(employee.staff_position_id, second.pk)
        self.assertEqual([item.pk for item in employees_of_position(second)], [employee.pk])
        self.assertEqual([item.pk for item in employees_of_position(first)], [older.pk])
        rows = self.client.get(POSITIONS_URL, {'section_id': self.section.pk}).json()['data']
        self.assertEqual([(row['occupied'], row['vacant']) for row in rows], [(1, 0), (1, 0)])

    def test_the_latin_of_the_row_is_taken_unless_the_form_sent_one(self):
        position = self.make_position('Бош муҳандис')
        position.name_latin = 'Boş muhandis'
        position.save()

        from_cyrillic_page = self.create(position='Бош муҳандис', staff_position_id=position.pk)
        from_latin_page = self.create(position='Бош муҳандис', position_latin='Bosh injener', staff_position_id=position.pk)

        self.assertEqual(from_cyrillic_page.position_latin, 'Boş muhandis')
        self.assertEqual(from_latin_page.position_latin, 'Boş injener')   # юборилгани (эски ёзув → янги алифбо)

    def test_a_form_changed_away_from_the_row_creates_a_plain_employee(self):
        position = self.make_position('Слесарь', section=self.section)
        cases = {
            'other name': {'section_id': self.section.pk, 'position': 'Токарь'},
            'other section': {'position': 'Слесарь'},
            'other department': {'department_id': self.other_department.pk, 'position': 'Слесарь'},
            'unknown row': {'section_id': self.section.pk, 'position': 'Слесарь', 'staff_position_id': 999999},
        }
        for case, data in cases.items():
            with self.subTest(case=case):
                data.setdefault('staff_position_id', position.pk)
                employee = self.create(**data)
                self.assertIsNone(employee.staff_position_id)
                self.assertEqual(employee.position_latin, '')

    def test_the_position_name_is_compared_without_case_and_extra_spaces(self):
        position = self.make_position('Бош  муҳандис')

        employee = self.create(position='бош муҳандис ', staff_position_id=position.pk)

        self.assertEqual(employee.staff_position_id, position.pk)

    def test_an_update_moves_the_employee_to_that_row(self):
        """2026-12-29 гача ўзгартиришда эътиборга олинмасди; энди карточкадаги «Лавозим» рўйхати шу майдонни юборади."""
        first = self.make_position('Слесарь')
        second = self.make_position('Слесарь')
        employee = self.create(position='Слесарь', staff_position_id=first.pk)

        response = self.client.patch(f'{EMPLOYEES_API}{employee.slug}/', {'staff_position_id': second.pk}, format='json')

        self.assertEqual(response.status_code, 200, response.content)
        employee.refresh_from_db()
        self.assertEqual(employee.staff_position_id, second.pk)
        self.assertNotIn('staff_position_id', response.json())    # фақат ёзиш учун
