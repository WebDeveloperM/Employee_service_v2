"""Ходимни таҳрирлаш саҳифасидаги «Лавозим» (2026-12-29): қўлда ёзилмайди, цех/бўлимнинг штат жадвалидан танланади.

Бўш иш ўрни йўқ лавозим танланмайди: «… бўш иш ўрни мавжуд эмас. Олдин штат очинг.» — саҳифада ҳам, серверда ҳам.
"""
import json
import re
from decimal import Decimal

from django.test import Client
from rest_framework.test import APIClient

from .latin import LANG_COOKIE
from .models import Employee, Section
from .staff import StaffTreeOrder, collect_staff_stats, current_staff_position_id, employees_of_position
from .test_staff import StaffTestCase


class StaffPositionChoiceTestCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.turner = self.make_position('Токарь', 1, section=self.section)
        self.fitter = self.make_position('Слесарь', 1, section=self.section)
        self.employee = self.make_employee('Токарь', self.department, self.section)

    def patch(self, employee=None, fmt='multipart', **data):
        return self.client.patch(f'/api/employees/{(employee or self.employee).slug}/', data, format=fmt)

    def assertRefused(self, response, text):
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(text, str(response.json()['staff_position_id']))


class ChooseStaffPositionTests(StaffPositionChoiceTestCase):
    def test_a_vacant_position_is_taken_and_the_employee_is_bound_to_that_row(self):
        response = self.patch(staff_position_id=self.fitter.pk)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['position'], 'Слесарь')
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.position, self.employee.staff_position_id), ('Слесарь', self.fitter.pk))

    def test_a_full_position_is_refused_and_nothing_is_saved(self):
        self.make_employee('Слесарь', self.department, self.section)

        self.assertRefused(
            self.patch(staff_position_id=self.fitter.pk, first_name='Бошқа', login='new_login'),
            '«Слесарь» учун бўш иш ўрни мавжуд эмас. Олдин штат очинг.',
        )
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.position, self.employee.first_name, self.employee.user_id), ('Токарь', 'Ism', None))

    def test_the_employees_share_must_fit(self):
        self.make_employee('Слесарь', self.department, self.section, staff_rate=Decimal('0.5'))

        self.assertRefused(self.patch(staff_position_id=self.fitter.pk), 'бўш штат 0,5, ходимнинг улуши эса 1. Олдин штат очинг.')

        Employee.objects.filter(pk=self.employee.pk).update(staff_rate=Decimal('0.5'))
        self.assertEqual(self.patch(staff_position_id=self.fitter.pk).status_code, 200)

    def test_the_own_position_needs_no_vacancy(self):
        """Ходим ўз жойини ўзи банд қилган: штат тўла (ёки ошиб кетган) бўлса ҳам, ўз лавозимида қолади."""
        self.make_employee('Токарь', self.department, self.section)   # 1 штатда 2 киши

        self.assertEqual(self.patch(staff_position_id=self.turner.pk).status_code, 200)

    def test_moving_to_another_unit(self):
        other = Section.objects.create(department=self.other_department, name='Омбор')
        storekeeper = self.make_position('Омборчи', 1, department=self.other_department, section=other)

        self.assertRefused(self.patch(staff_position_id=storekeeper.pk), 'штатига тегишли эмас')
        response = self.patch(department_id=self.other_department.pk, section_id=other.pk, staff_position_id=storekeeper.pk)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([item.pk for item in employees_of_position(storekeeper)], [self.employee.pk])
        self.assertEqual(employees_of_position(self.turner), [])

    def test_the_departments_own_position_with_an_empty_section(self):
        chief = self.make_position('Цех бошлиғи', 1)

        response = self.patch(department_id=self.department.pk, section_id='', staff_position_id=chief.pk)

        self.assertEqual(response.status_code, 200, response.content)
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.section_id, self.employee.staff_position_id), (None, chief.pk))

    def test_same_named_rows_are_told_apart(self):
        self.make_employee('Слесарь', self.department, self.section, staff_position=self.fitter)
        second = self.make_position('Слесарь', 1, section=self.section)

        self.assertRefused(self.patch(staff_position_id=self.fitter.pk), 'бўш иш ўрни мавжуд эмас')
        self.assertEqual(self.patch(staff_position_id=second.pk).status_code, 200)
        self.assertEqual([item.pk for item in employees_of_position(second)], [self.employee.pk])

    def test_unknown_row_and_a_section_without_staff_are_refused(self):
        self.assertRefused(self.patch(staff_position_id=999999), 'штат жадвалида топилмади')
        apprentices = Section.objects.create(department=self.department, name='Шогиртлар')
        row = self.make_position('Шогирт', 5, section=apprentices)

        self.assertRefused(self.patch(section_id=apprentices.pk, staff_position_id=row.pk), 'штат ажратилмайди')

    def test_latin_name_follows_the_chosen_row(self):
        self.employee.position_latin = 'Tokar'
        self.employee.save()

        self.patch(staff_position_id=self.fitter.pk)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.position_latin, '')   # эски лавозимнинг лотинчаси янгисига ёпишмайди

        self.turner.name_latin = 'Tokar usta'
        self.turner.save()
        self.patch(staff_position_id=self.turner.pk)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.position_latin, 'Tokar usta')

    def test_without_the_field_nothing_changes_for_other_systems(self):
        """TB ва табелчи API лавозимни матн билан юборади: улар учун штат текширилмайди."""
        for data in ({'position': 'Пайвандчи'}, {'position': 'Пайвандчи', 'staff_position_id': ''}):
            self.assertEqual(self.patch(**data).status_code, 200)
        self.employee.refresh_from_db()
        self.assertEqual((self.employee.position, self.employee.staff_position_id), ('Пайвандчи', None))


class CurrentStaffPositionTests(StaffPositionChoiceTestCase):
    def test_which_row_the_employee_occupies(self):
        second = self.make_position('Токарь', 1, section=self.section)
        other = self.make_employee(' токарь ', self.department, self.section)
        self.assertEqual((current_staff_position_id(self.employee), current_staff_position_id(other)), (self.turner.pk, second.pk))

        self.employee.staff_position = second
        self.employee.save()
        self.assertEqual(current_staff_position_id(self.employee), second.pk)
        self.assertEqual(current_staff_position_id(other), self.turner.pk)

    def test_no_row(self):
        apprentices = Section.objects.create(department=self.department, name='Шогиртлар')
        self.make_position('Токарь', 1, section=apprentices)
        for employee in (
            self.make_employee('Пайвандчи', self.department, self.section), self.make_employee('', self.department, self.section),
            self.make_employee('Токарь', self.department), self.make_employee('Токарь'),
            self.make_employee('Токарь', self.department, apprentices),
        ):
            self.assertIsNone(current_staff_position_id(employee))

    def test_an_inactive_employee_still_has_a_row(self):
        self.employee.is_active = False
        self.employee.save()

        self.assertEqual(current_staff_position_id(self.employee), self.turner.pk)


class ApprenticePositionTests(StaffPositionChoiceTestCase):
    """Шогирд (2026-12-30): штат лавозими танланади, ёнига «шогирди» ёзилади — «Слесарь шогирди». Бўш иш ўрни керак эмас."""

    def setUp(self):
        super().setUp()
        self.holder = self.make_employee('Слесарь', self.department, self.section)   # «Слесарь»нинг ягона жойи банд
        shop = Section.objects.create(department=self.other_department, name='Шогиртлар')
        self.apprentice = self.make_employee('Услубчи шогирд', self.other_department, shop)

    def move(self, employee=None, **data):
        payload = {
            'department_id': self.department.pk, 'section_id': self.section.pk,
            'staff_position_id': self.fitter.pk, 'position_suffix': '  шогирди ', **data,
        }
        return self.patch(employee or self.apprentice, **payload)

    def test_an_apprentice_joins_a_full_position_and_takes_no_place(self):
        before = collect_staff_stats()
        response = self.move()

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['position'], 'Слесарь шогирди')
        self.apprentice.refresh_from_db()
        self.assertEqual(
            (self.apprentice.position, self.apprentice.section_id, self.apprentice.staff_position_id),
            ('Слесарь шогирди', self.section.pk, None),
        )
        after = collect_staff_stats()
        self.assertEqual((after.own, after.by_position), (before.own, before.by_position))
        self.assertEqual([item.pk for item in employees_of_position(self.fitter)], [self.holder.pk])
        # Рўйхатда — ўз бўлимида, штатдаги ходимлардан кейин.
        order = StaffTreeOrder().sorted_ids(Employee.objects.filter(section=self.section))
        self.assertEqual(order, [self.employee.pk, self.holder.pk, self.apprentice.pk])

    def test_without_the_text_the_vacancy_rule_stays(self):
        for suffix in ('', '   '):
            self.assertRefused(self.move(position_suffix=suffix), 'Олдин штат очинг')
        self.move()
        self.assertRefused(self.patch(self.apprentice, staff_position_id=self.fitter.pk), 'Олдин штат очинг')   # шогирд ходим бўлиши учун ўрин керак

        self.fitter.staff_count = 2
        self.fitter.save()
        self.assertEqual(self.patch(self.apprentice, staff_position_id=self.fitter.pk).json()['position'], 'Слесарь')
        self.assertEqual(collect_staff_stats().occupied_for(self.fitter), 2)

    def test_an_employee_who_becomes_an_apprentice_frees_the_place(self):
        self.employee.staff_position = self.turner
        self.employee.save()

        self.assertEqual(self.patch(staff_position_id=self.turner.pk, position_suffix='шогирти').json()['position'], 'Токарь шогирти')
        self.employee.refresh_from_db()
        self.assertIsNone(self.employee.staff_position_id)
        self.assertEqual(collect_staff_stats().occupied_for(self.turner), 0)

    def test_wrong_texts_are_refused(self):
        self.make_position('Слесарь шогирди', 1, section=self.section)
        for data, text in (
            ({'position_suffix': 'катта'}, 'фақат шогирдлар учун'),                    # оддий ходим штатдан ташқарида қолмасин
            ({'position_suffix': 'Шогирди'}, 'алоҳида лавозим'),
            ({'position_suffix': 'шогирди', 'staff_position_id': ''}, 'Аввал штатдаги лавозимни танланг'),
        ):
            response = self.move(**data)
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn(text, str(response.json()['position_suffix']))
        self.assertRefused(self.move(section_id=''), 'штатига тегишли эмас')
        self.apprentice.refresh_from_db()
        self.assertEqual(self.apprentice.position, 'Услубчи шогирд')

    def test_latin_name(self):
        latin = lambda: Employee.objects.get(pk=self.apprentice.pk).position_latin
        self.move(position_suffix_latin='şogirdi')
        self.assertEqual(latin(), '')   # лавозимнинг лотинчаси йўқ: ярим лотинча ном ёзилмайди

        self.fitter.name_latin = 'Slesar'
        self.fitter.save()
        self.move(position_suffix_latin=' şogirdi ')
        self.assertEqual(latin(), 'Slesar şogirdi')
        self.move()   # кирилл тилидаги саҳифа лотинчасини юбормайди: ўша ном — лотинчаси қолади
        self.assertEqual(latin(), 'Slesar şogirdi')
        other = self.make_employee('', self.department, self.section)
        self.assertEqual(self.move(other).json()['position_latin'], 'Slesar şogirdi')   # шу номли ходимдагиси
        self.move(position_suffix='шогирти')
        self.assertEqual(latin(), '')   # эскисининг лотинчаси янгисига ёпишмайди


class ApprenticeSectionPositionsTests(StaffPositionChoiceTestCase):
    """«Шогиртлар» бўлимидаги ходим учун рўйхат: цехнинг барча штат лавозимлари (бўлимнинг ўз штати йўқ)."""

    def names(self, department, client=None):
        return (client or self.client).get(f'/api/template/staff/departments/{department.pk}/position-names/')

    def test_all_positions_of_the_department_once_and_in_order(self):
        apprentices = Section.objects.create(department=self.department, name='Шогиртлар')
        self.make_position('Шогирд', 3, section=apprentices)            # штатсиз бўлимники — керак эмас
        self.make_position('Омборчи', 1, department=self.other_department)
        self.make_position('  токарь ', 1)                              # цехнинг ўзида ҳам бор
        self.make_position('Аппаратчи', 1)
        self.fitter.name_latin = 'Slesar'
        self.fitter.save()

        response = self.names(self.department)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [(item['name'], item['name_latin']) for item in response.json()['data']],
            [('Аппаратчи', ''), ('Слесарь', 'Slesar'), ('Токарь', '')],
        )

    def test_only_admin_and_hr(self):
        client = APIClient()
        client.force_authenticate(self.regular)
        self.assertEqual(self.names(self.department, client).status_code, 403)
        self.assertEqual(self.client.get('/api/template/staff/departments/999999/position-names/').status_code, 404)

    def test_the_position_is_saved_as_text_and_takes_no_place(self):
        apprentices = Section.objects.create(department=self.department, name='Шогиртлар')
        apprentice = self.make_employee('Мухандис технолог шогирти', self.department, apprentices)

        response = self.patch(apprentice, section_id=apprentices.pk, position='Токарь шогирди', position_latin='')

        self.assertEqual((response.status_code, response.json()['position']), (200, 'Токарь шогирди'))
        self.assertEqual(collect_staff_stats().occupied_for(self.turner), 1)


class EditPageTests(StaffPositionChoiceTestCase):
    def page(self, path, lang='cyrl'):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(self.admin)
        web.cookies[LANG_COOKIE] = lang
        response = web.get(path)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_place_cannot_be_changed_in_the_card(self):
        for lang in ('cyrl', 'latn'):
            with self.subTest(lang=lang):
                html = self.page(f'/employees/{self.employee.slug}/edit/', lang)

                self.assertRegex(html, r'<select id="department_id"[^>]* disabled>')
                self.assertRegex(html, r'<select id="section_id"[^>]* disabled>')
                self.assertRegex(html, r'<input type="text" id="boss_full_name"[^>]* disabled>')
                self.assertRegex(html, r'<input type="text" id="grade"[^>]* disabled>')
                self.assertRegex(html, r'<input type="text" id="position" value="Токарь"[^>]* disabled>')
                self.assertRegex(html, r'<input type="text" id="transfer_boss_full_name"[^>]* disabled>')   # янги цехники, ўзи чиқади
                self.assertNotIn('id="staff_position_id"', html)
                self.assertIn('Цех, бўлим, цех раҳбари, даража ва лавозим фақат буйруқ билан ўзгаради', html)
                self.assertIn('id="transferModal"', html)
                # Эски очиқ саҳифадан сақлаш ҳам ходимни кўчириб юбормасин: бу майдонлар умуман юборилмайди.
                save = html[html.index('async function saveEmployeePage'):]
                save = save[:save.index('</script>')]
                for name in ('department_id', 'section_id', 'boss_full_name', 'grade', 'position', 'position_latin', 'staff_position_id'):
                    self.assertNotIn(f"'{name}'", save)

    def test_the_locked_position_is_shown_in_the_language_of_the_page(self):
        Employee.objects.filter(pk=self.employee.pk).update(position_latin='Tokar')

        self.assertRegex(self.page(f'/employees/{self.employee.slug}/edit/', 'latn'), r'id="position" value="Tokar"[^>]* disabled>')
        self.assertRegex(self.page(f'/employees/{self.employee.slug}/edit/'), r'id="position" value="Токарь"[^>]* disabled>')

    def test_the_transfer_modal_has_the_list_in_both_languages(self):
        apprentices = Section.objects.create(department=self.department, name='Шогиртлар')
        extra = Section.objects.create(department=self.department, name='Св.шт.')
        for lang in ('cyrl', 'latn'):
            html = self.page(f'/employees/{self.employee.slug}/edit/', lang)
            self.assertIn('<select id="transfer_staff_position_id"', html)
            self.assertIn('id="transfer_position_suffix"', html)   # шогирд учун: лавозимдан кейинги матн
            self.assertEqual('id="transfer_position_suffix_latin"' in html, lang == 'latn')
            self.assertRegex(html, r'<a id="transfer_openStaffPageButton" href="/staff/" target="_blank"')   # «+»: штат жадвали янги ойнада
            payload = json.loads(re.search(r'<script id="employeePosition" type="application/json">(.*?)</script>', html, re.S).group(1))
            self.assertEqual(payload, {
                'staff_position_id': self.turner.pk, 'department_id': self.department.pk,
                'section_id': self.section.pk, 'staff_rate': 1, 'no_staff_section_ids': [apprentices.pk, extra.pk], 'apprentice_section_ids': [apprentices.pk],
            })

    def test_the_view_page_shows_plain_text(self):
        html = self.page(f'/employees/{self.employee.slug}/')

        self.assertNotIn('staff_position_id"', html)
        self.assertNotIn('openStaffPageButton"', html)
        self.assertNotIn('position_suffix"', html)
        self.assertNotIn('id="employeePosition"', html)
        self.assertRegex(html, r'id="position" value="Токарь"[^>]*disabled')
