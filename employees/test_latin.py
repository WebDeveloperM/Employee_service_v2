"""«Özbek (lotin)» тили: ўгириш қоидалари, лотинча майдонлар, тил танлаш ва «Excelдан тўлиқ импорт»."""
import json
import re
from io import BytesIO

import openpyxl
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from rest_framework.test import APIClient

from .latin import _LETTERS, LANG_COOKIE, has_cyrillic, old_latin_to_new, to_latin
from .latin_import import HEADER_COLUMNS, LATIN_COLUMNS, header_key
from .models import (
    Department, Employee, EmployeeCategory, PositionCategory, ROLE_ADMIN, ROLE_USER, Section, UserProfile, WorkSchedule,
)

LATIN_JS = settings.BASE_DIR / 'employees' / 'static' / 'app' / 'latin.js'
IMPORT_URL = '/api/template/employees/import-latin/'
TEMPLATE_URL = '/api/template/employees/import-latin/template/'

# static/app/latin.js ҳам шу натижаларни беради (ўгириш қоидалари иккала томонда бир хил).
TRANSLITERATIONS = [
    ('Ходимлар рўйхати', 'Xodimlar röyxati'),
    ('Цех раҳбари', 'Sex rahbari'),
    ('4-Цех', '4-Sex'),
    ('Иш тартиби', 'Iş tartibi'),
    ('Эркак', 'Erkak'),
    ('Аёл', 'Ayol'),
    ('Меҳнат таътилида', "Mehnat ta'tilida"),
    ('Ғўза', 'Ğöza'),
    ('Чиқиш', 'Çiqiş'),
    ('ФАЗИЛОВ АКБАР АЛИШЕРОВИЧ', 'FAZILOV AKBAR ALIŞEROVIÇ'),
    ('МУСТАФОЕВ БАХТИЁР ЖУМАБОЕВИЧ', 'MUSTAFOYEV BAXTIYOR JUMABOYEVIÇ'),
    ('Ёқубов Юсуф', 'Yoqubov Yusuf'),
    ('Ергаш', 'Yergaş'),
    ('лицей', 'litsey'),
    ('Слесарь', 'Slesar'),
    ('Каримов Ю.Б.', 'Karimov Yu.B.'),
    ('Директорнинг молия ва иқтисодиёт бўйича ўринбосари', 'Direktorning moliya va iqtisodiyot böyiça örinbosari'),
    ('Excel импорти', 'Excel importi'),
    ('already latin', 'already latin'),
]


class TransliterationTests(TestCase):
    def test_cyrillic_becomes_the_new_latin_alphabet(self):
        for cyrillic, latin in TRANSLITERATIONS:
            with self.subTest(cyrillic):
                self.assertEqual(to_latin(cyrillic), latin)

    def test_the_new_alphabet_has_no_old_digraphs(self):
        """Янги алифбо: Ö ö, Ğ ğ, Ş ş, Ç ç — oʻ, gʻ, sh, ch ўрнига."""
        self.assertEqual(to_latin('Ўғил шоҳ Чўлпон'), 'Öğil şoh Çölpon')
        self.assertEqual(to_latin('ЎҒИЛ ШОҲ ЧЎЛПОН'), 'ÖĞIL ŞOH ÇÖLPON')

    def test_old_latin_spelling_is_moved_to_the_new_alphabet(self):
        self.assertEqual(old_latin_to_new("ALISHER O'G'LI"), 'ALIŞER ÖĞLI')
        self.assertEqual(old_latin_to_new('Alisher oʻgʻli'), 'Alişer öğli')
        self.assertEqual(old_latin_to_new('Shavkat Choriyev'), 'Şavkat Çoriyev')
        self.assertEqual(old_latin_to_new("Is'hoq"), "Is'hoq")      # тутуқ белгили s'h — бу «ş» эмас

    def test_the_browser_script_uses_the_same_letters(self):
        """latin.js — latin.py нинг нусхаси: ҳарфлар жадвали бир хил (контекст қоидалари: е → ye/e, ц → ts/s)."""
        source = LATIN_JS.read_text(encoding='utf-8')
        table = source[source.index('var LETTERS = {'):source.index('};', source.index('var LETTERS = {'))]
        letters = {}
        for key, value in re.findall(r"""'(\\u[0-9a-f]{4}|[^'\\])': ("'"|'[^']*')""", table):
            letters[chr(int(key[2:], 16)) if key.startswith('\\u') else key] = value[1:-1]
        self.assertEqual(letters, _LETTERS)
        for rule in ("lower === 'е'", "lower === 'ц'", "'ye'", "'ts'"):
            self.assertIn(rule, source)


def make_admin(username='latin_admin'):
    user = User.objects.create_user(username=username, password='secret123')
    UserProfile.objects.create(user=user, role=ROLE_ADMIN)
    return user


def xlsx(rows):
    workbook = openpyxl.Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return SimpleUploadedFile('lotin.xlsx', buffer.getvalue())


class LatinFieldsApiTests(TestCase):
    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(user=make_admin())
        self.department = Department.objects.create(name='4-Цех', boss_full_name='Бобоев Б.Б.', name_latin='4-sex')
        self.employee = Employee.objects.create(
            first_name='Акбар', last_name='Фазилов', surname='Алишерович', tabel_number='L-1', position='Слесарь',
            department=self.department, first_name_latin='Akbar',
        )

    def test_the_api_returns_the_latin_values_next_to_the_cyrillic_ones(self):
        item = self.api.get('/api/template/employees/').json()['data'][0]

        self.assertEqual((item['first_name'], item['first_name_latin']), ('Акбар', 'Akbar'))
        self.assertEqual((item['last_name_latin'], item['surname_latin'], item['position_latin']), ('', '', ''))
        self.assertEqual((item['department']['name'], item['department']['name_latin']), ('4-Цех', '4-sex'))
        self.assertEqual(item['department']['boss_full_name_latin'], '')

    def test_saving_moves_old_latin_spelling_to_the_new_alphabet(self):
        response = self.api.patch(f'/api/employees/{self.employee.slug}/', {'surname_latin': "Alisher o'g'li"}, format='json')

        self.assertEqual(response.status_code, 200, response.content)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.surname_latin, 'Alişer öğli')
        self.assertEqual(self.employee.surname, 'Алишерович')   # кириллча ўзгармайди

    def test_cyrillic_letters_are_refused_in_a_latin_field(self):
        response = self.api.patch(f'/api/employees/{self.employee.slug}/', {'first_name_latin': 'Акбар'}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('first_name_latin', response.json())

    def test_search_finds_employees_by_their_latin_name(self):
        Employee.objects.create(first_name='Бошқа', last_name='Ходим', tabel_number='L-2')
        self.employee.surname_latin = 'Alişer öğli'
        self.employee.save()

        found = self.api.get('/api/template/employees/', {'search': 'alisher'}).json()['data']   # эски ёзувда ҳам

        self.assertEqual([item['tabel_number'] for item in found], ['L-1'])


class LanguageSwitchTests(TestCase):
    def setUp(self):
        self.admin = make_admin()
        self.department = Department.objects.create(name='4-Цех', name_latin='To‘rtinchi sex')
        self.client = Client(HTTP_HOST='192.168.101.6')
        self.client.force_login(self.admin)

    def test_cyrillic_is_the_default_and_the_switcher_offers_both_languages(self):
        html = self.client.get('/employees/').content.decode()

        self.assertIn('<html lang="uz-Cyrl">', html)
        self.assertIn('id="uiLanguageSelect"', html)
        self.assertIn('<option value="cyrl" data-no-translit selected>Ўзбек (кирилл)</option>', html)
        self.assertIn('<option value="latn" data-no-translit >Özbek (lotin)</option>', html)
        self.assertIn('app/latin.js', html)
        self.assertNotIn('latin-overrides', html)   # кирилл тилида луғат керак эмас

    def test_the_latin_cookie_switches_the_page_and_sends_the_database_latin_names(self):
        self.client.cookies[LANG_COOKIE] = 'latn'

        html = self.client.get('/employees/').content.decode()

        self.assertIn('<html lang="uz-Latn">', html)
        self.assertIn('<option value="latn" data-no-translit selected>Özbek (lotin)</option>', html)
        overrides = json.loads(re.search(r'<script id="latin-overrides" type="application/json">(.*?)</script>', html).group(1))
        self.assertEqual(overrides['4-Цех'], 'To‘rtinchi sex')

    def test_the_login_page_has_the_switcher_too(self):
        anonymous = Client(HTTP_HOST='192.168.101.6')
        anonymous.cookies[LANG_COOKIE] = 'latn'

        html = anonymous.get('/login/').content.decode()

        self.assertIn('<html lang="uz-Latn">', html)
        self.assertIn('id="uiLanguageSelect"', html)
        self.assertIn('app/latin.js', html)

    def test_the_employee_card_sends_its_own_latin_values_in_latin_mode(self):
        employee = Employee.objects.create(
            first_name='Акбар', last_name='Фазилов', surname='Алишерович', tabel_number='L-9', surname_latin='Alişer öğli',
        )
        self.client.cookies[LANG_COOKIE] = 'latn'

        html = self.client.get(f'/employees/{employee.slug}/').content.decode()

        overrides = json.loads(re.search(r'<script id="latin-page-overrides" type="application/json">(.*?)</script>', html).group(1))
        self.assertEqual(overrides, {'Алишерович': 'Alişer öğli'})
        self.assertIn('data-translit-values', html)   # кўриш режими: ўчирилган майдонлар ҳам ўгирилади

    def test_the_edit_page_never_marks_inputs_for_transliteration(self):
        """Таҳрирлашда майдон қийматлари — маълумот: улар ўгирилса, кириллча базага лотинча ёзилиб қоларди."""
        employee = Employee.objects.create(first_name='Акбар', last_name='Фазилов', tabel_number='L-10')

        html = self.client.get(f'/employees/{employee.slug}/edit/').content.decode()

        self.assertNotIn('data-translit-values', html)
        self.assertIn('id="first_name_latin"', html)
        self.assertIn('placeholder="Akbar"', html)   # бўш бўлса — автоматик ўгирилгани


class LatinImportTests(TestCase):
    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(user=make_admin())
        self.department = Department.objects.create(name='4-Цех', boss_full_name='Бобоев Б.Б.')
        self.section = Section.objects.create(department=self.department, name='Лаборатория')
        self.category = PositionCategory.objects.create(name='Мутахассис-тест')
        self.employee_category = EmployeeCategory.objects.create(name='Техник-тест')
        self.schedule = WorkSchedule.objects.create(name='Сменада-тест')
        self.akbar = Employee.objects.create(
            first_name='Акбар', last_name='Фазилов', surname='Алишерович', tabel_number='005400', position='Слесарь',
            department=self.department, section=self.section, position_category=self.category,
            employee_category=self.employee_category, work_schedule=self.schedule, gender='M',
        )
        self.olim = Employee.objects.create(first_name='Олим', last_name='Каримов', tabel_number='77', department=self.department)

    HEADERS = ['Табель рақами', 'Исм', 'Фамилия', 'Отасининг исми', 'Жинси', 'Цех', 'Цех раҳбари', 'Бўлим', 'Лавозим',
               'Ҳолати', 'Лавозим тоифаси', 'Ходимлар тоифаси', 'Иш тартиби']

    def post(self, rows, dry_run=False):
        return self.api.post(IMPORT_URL, {'excel_file': xlsx(rows), 'dry_run': 'true' if dry_run else 'false'}, format='multipart')

    def akbar_row(self, **changes):
        values = dict(zip(self.HEADERS, [
            '005400', 'Akbar', 'Fazilov', 'Alişer öğli', 'Erkak', '4-sex', 'Boboyev B.B.', 'Laboratoriya', 'Slesar',
            'Faol', 'Mutaxassis', 'Texnik xodimlar', 'Smenada',
        ]))
        values.update(changes)
        return [values[header] for header in self.HEADERS]

    def test_the_columns_are_the_export_columns_without_gender_and_status(self):
        self.assertEqual([column.header for column in LATIN_COLUMNS], [
            'Табель рақами', 'Исм', 'Фамилия', 'Отасининг исми', 'Цех', 'Цех раҳбари', 'Бўлим', 'Лавозим',
            'Лавозим тоифаси', 'Ходимлар тоифаси', 'Иш тартиби',
        ])

    def test_headers_may_be_cyrillic_or_latin_in_the_old_or_new_spelling(self):
        for spelling in ('Бўлим', "Bo'lim", 'Bölim', 'BOLIM', 'Бўлим (лотин)'):
            self.assertEqual(HEADER_COLUMNS[header_key(spelling)].key, 'section', spelling)
        self.assertEqual(header_key('Sex rahbari'), header_key('Цех раҳбари'))
        self.assertEqual(header_key('Ish tartibi'), header_key('Иш тартиби'))

    def test_dry_run_checks_the_file_and_saves_nothing(self):
        response = self.post([self.HEADERS, self.akbar_row()], dry_run=True)

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual((payload['rows'], payload['matched']), (1, 1))
        self.assertEqual(payload['changes'], {
            'employee': 1, 'department': 1, 'section': 1, 'position_category': 1, 'employee_category': 1, 'work_schedule': 1,
        })
        self.assertEqual(payload['automatic_columns'], ['Жинси', 'Ҳолати'])
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, '')

    def test_import_writes_every_latin_value_to_its_own_place(self):
        response = self.post([self.HEADERS, self.akbar_row()])

        self.assertEqual(response.status_code, 200, response.content)
        self.akbar.refresh_from_db()
        self.department.refresh_from_db()
        self.section.refresh_from_db()
        self.assertEqual(
            (self.akbar.first_name_latin, self.akbar.last_name_latin, self.akbar.surname_latin, self.akbar.position_latin),
            ('Akbar', 'Fazilov', 'Alişer öğli', 'Slesar'),
        )
        self.assertEqual((self.department.name_latin, self.department.boss_full_name_latin), ('4-sex', 'Boboyev B.B.'))
        self.assertEqual(self.section.name_latin, 'Laboratoriya')
        self.assertEqual(PositionCategory.objects.get(pk=self.category.pk).name_latin, 'Mutaxassis')
        self.assertEqual(EmployeeCategory.objects.get(pk=self.employee_category.pk).name_latin, 'Texnik xodimlar')
        self.assertEqual(WorkSchedule.objects.get(pk=self.schedule.pk).name_latin, 'Smenada')
        # Кириллча маълумот ўзгармайди.
        self.assertEqual((self.akbar.first_name, self.department.name, self.section.name), ('Акбар', '4-Цех', 'Лаборатория'))

    def test_a_second_import_of_the_same_file_changes_nothing(self):
        self.post([self.HEADERS, self.akbar_row()])

        payload = self.post([self.HEADERS, self.akbar_row()], dry_run=True).json()

        self.assertEqual(sum(payload['changes'].values()), 0)

    def test_empty_cells_and_missing_columns_leave_values_alone(self):
        self.akbar.position_latin = 'Slesar'
        self.akbar.save()

        response = self.post([['Табель рақами', 'Исм', 'Лавозим'], ['005400', 'Akbar', None]])

        self.assertEqual(response.status_code, 200, response.content)
        self.akbar.refresh_from_db()
        self.assertEqual((self.akbar.first_name_latin, self.akbar.position_latin, self.akbar.last_name_latin), ('Akbar', 'Slesar', ''))

    def test_old_latin_spelling_is_converted_on_import(self):
        response = self.post([['Tabel raqami', 'Otasining ismi'], ['005400', "ALISHER O'G'LI"]])

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['converted_old_latin'], 1)
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.surname_latin, 'ALIŞER ÖĞLI')

    def test_a_cyrillic_value_is_an_error_and_nothing_is_saved(self):
        response = self.post([self.HEADERS, self.akbar_row(), ['77', 'Олим']])

        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertEqual([(error['row'], error['tabel_number'], error['column']) for error in errors], [(3, '77', 'Исм')])
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, '')   # биринчи қатор ҳам сақланмаган

    def test_one_department_written_two_ways_is_an_error(self):
        response = self.post([['Табель рақами', 'Цех'], ['005400', '4-sex'], ['77', '4-Sex']])

        self.assertEqual(response.status_code, 400)
        error = response.json()['errors'][0]
        self.assertEqual((error['row'], error['column']), (2, 'Цех'))
        self.assertIn('«4-Цех»', error['message'])
        self.assertIn('«4-sex» (2-қатор)', error['message'])
        self.assertIn('«4-Sex» (3-қатор)', error['message'])

    def test_unknown_tabels_are_reported_and_skipped(self):
        response = self.post([['Табель рақами', 'Исм'], ['005400', 'Akbar'], ['999', 'Kimdir']])

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['not_found'], [{'row': 3, 'tabel_number': '999'}])

    def test_a_tabel_that_lost_its_leading_zeros_in_excel_is_still_found(self):
        response = self.post([['Табель рақами', 'Исм'], [5400, 'Akbar']])

        self.assertEqual(response.status_code, 200, response.content)
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, 'Akbar')

    def test_duplicate_tabel_rows_are_an_error(self):
        response = self.post([['Табель рақами', 'Исм'], ['77', 'Olim'], ['77', 'Olimjon']])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['errors'][0]['row'], 3)

    def test_a_file_without_a_tabel_column_is_refused(self):
        response = self.post([['Исм', 'Фамилия'], ['Akbar', 'Fazilov']])

        self.assertEqual(response.status_code, 400)
        self.assertIn('Табель рақами', response.json()['message'])

    def test_unknown_columns_are_skipped_and_named(self):
        response = self.post([['№', 'Табель рақами', 'Исм', 'Туғилган сана'], [1, '005400', 'Akbar', '01.01.1990']])

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['ignored_columns'], ['№', 'Туғилган сана'])

    def test_only_admin_and_hr_can_import(self):
        plain = User.objects.create_user(username='latin_plain', password='secret123')
        UserProfile.objects.create(user=plain, role=ROLE_USER)
        api = APIClient()
        api.force_authenticate(user=plain)

        response = api.post(IMPORT_URL, {'excel_file': xlsx([['Табель рақами', 'Исм'], ['77', 'Olim']])}, format='multipart')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(api.get(TEMPLATE_URL).status_code, 403)

    def test_the_template_lists_every_employee_with_ready_latin_values(self):
        self.akbar.first_name_latin = 'Akbarjon'
        self.akbar.save()

        response = self.api.get(TEMPLATE_URL)

        self.assertEqual(response.status_code, 200)
        sheet = openpyxl.load_workbook(BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(list(rows[0]), [column.header for column in LATIN_COLUMNS])
        by_tabel = {row[0]: row for row in rows[1:]}
        self.assertEqual(by_tabel['005400'][1:4], ('Akbarjon', 'Fazilov', 'Alişeroviç'))   # базадаги лотинча ёки автоматик
        self.assertEqual(by_tabel['005400'][4], '4-Sex')
        self.assertFalse(any(has_cyrillic(value) for row in rows[1:] for value in row))
        # Шаблонни ўзгартирмай қайта юкласа ҳам ишлайди.
        self.assertEqual(self.api.post(IMPORT_URL, {'excel_file': SimpleUploadedFile('t.xlsx', response.content)}, format='multipart').status_code, 200)

    def test_the_page_has_the_button_and_the_column_list(self):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(User.objects.get(username='latin_admin'))

        html = web.get('/employees/').content.decode()

        self.assertIn('onclick="openLatinImportModal()"', html)
        self.assertIn('Excelдан тўлиқ импорт', html)
        self.assertLess(html.index('openLatinImportModalButton'), html.index('openImportModalButton'))   # «Excel импорти» дан чапда
        modal = html[html.index('id="latinImportModal"'):html.index('id="phoneImportModal"')]
        for column in LATIN_COLUMNS:
            self.assertIn(f'<span data-no-translit>{column.header}</span>', modal)
        self.assertIn('<span data-no-translit>Жинси, Ҳолати</span>', modal)
        self.assertIn(f"apiRequest('{IMPORT_URL.removeprefix('/api')}'", html)
