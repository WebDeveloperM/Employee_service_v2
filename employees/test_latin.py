"""«Özbek (lotin)» тили: ўгириш қоидалари, лотинча майдонлар, тил танлаш ва «Excelдан тўлиқ импорт».

Сайт матни лотинчага ўгирилади, маълумот (ходим, цех, бўлим, рўйхатлар) эса йўқ: лотинчаси киритилган бўлса — ўша,
бўлмаса кириллчаси.
"""
import json
import re
from io import BytesIO

import openpyxl
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from rest_framework.test import APIClient

from .latin import _LETTERS, LANG_COOKIE, add_override, employee_latin_full_name, old_latin_to_new, to_latin
from .latin_import import FIELD_BY_KEY, LATIN_FIELDS, MAX_ROWS, SCRIPT_CYRILLIC, SCRIPT_LATIN, TABEL_HEADER, parse_header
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
        Department.objects.create(name='5-Цех')                   # лотинчаси киритилмаган
        WorkSchedule.objects.create(name='Кундузги-тест', name_latin='Kunduzgi')
        self.client.cookies[LANG_COOKIE] = 'latn'

        html = self.client.get('/employees/').content.decode()

        self.assertIn('<html lang="uz-Latn">', html)
        self.assertIn('<option value="latn" data-no-translit selected>Özbek (lotin)</option>', html)
        overrides = json.loads(re.search(r'<script id="latin-overrides" type="application/json">(.*?)</script>', html).group(1))
        self.assertEqual(overrides['4-Цех'], 'To‘rtinchi sex')
        self.assertEqual(overrides['Кундузги-тест'], 'Kunduzgi')
        self.assertEqual(overrides['5-Цех'], '5-Цех')   # маълумот автоматик ўгирилмайди: кириллчасича қолади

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
        # Лотинчаси киритилмаганлари — ўзи: саҳифада кириллчасича қолади.
        self.assertEqual(overrides, {'Алишерович': 'Alişer öğli', 'Акбар': 'Акбар', 'Фазилов': 'Фазилов'})
        self.assertIn('data-translit-values', html)   # кўриш режими: ўчирилган майдонлар ҳам луғат бўйича

    def test_the_header_sends_the_current_users_own_employee_data(self):
        Employee.objects.create(
            first_name='Акбар', last_name='Фазилов', tabel_number='L-11', position='Слесарь', position_latin='Slesar',
            user=self.admin,
        )
        self.client.cookies[LANG_COOKIE] = 'latn'

        html = self.client.get('/employees/').content.decode()

        overrides = json.loads(re.search(r'<script id="latin-overrides" type="application/json">(.*?)</script>', html).group(1))
        self.assertEqual((overrides['Слесарь'], overrides['Акбар']), ('Slesar', 'Акбар'))

    def test_the_edit_page_never_marks_inputs_for_transliteration(self):
        """Таҳрирлашда майдон қийматлари — маълумот: улар ўгирилса, кириллча базага лотинча ёзилиб қоларди."""
        employee = Employee.objects.create(first_name='Акбар', last_name='Фазилов', tabel_number='L-10')

        html = self.client.get(f'/employees/{employee.slug}/edit/').content.decode()

        self.assertNotIn('data-translit-values', html)
        self.assertIn('id="first_name_latin"', html)
        self.assertIn('placeholder="Лотин алифбосида"', html)
        self.assertNotIn('Akbar', html)   # бўш лотинча майдонга автоматик ўгирилгани таклиф қилинмайди


class DataIsNotTransliteratedTests(TestCase):
    """Маълумотнинг лотинчаси фақат киритилганидан: бўлмаса кириллчаси кўрсатилади (latin.js луғат орқали)."""

    def test_a_value_without_latin_stays_as_is_but_never_hides_an_entered_latin(self):
        overrides = {}
        add_override(overrides, 'Азамат', '')
        self.assertEqual(overrides, {'Азамат': 'Азамат'})
        add_override(overrides, 'Азамат', 'Azamat')
        add_override(overrides, 'Азамат', '')          # бошқа ходимнинг бўш лотинчаси киритилганини ўчирмайди
        self.assertEqual(overrides, {'Азамат': 'Azamat'})

    def test_the_full_name_uses_cyrillic_where_latin_is_missing(self):
        employee = Employee(last_name='Фармонов', first_name='Азамат', surname='Акрам ўғли', first_name_latin='Azamat', tabel_number='1')

        self.assertEqual(employee_latin_full_name(employee), 'Фармонов Azamat Акрам ўғли')

    def test_the_access_page_api_sends_latin_pairs(self):
        api = APIClient()
        api.force_authenticate(user=make_admin())
        Employee.objects.create(first_name='Азамат', last_name='Фармонов', tabel_number='321', position='Оператор', last_name_latin='Farmonov')

        item = next(row for row in api.get('/api/template/user-access/', {'search': '321'}).json()['data'] if row['tabel_number'] == '321')

        self.assertEqual((item['last_name_latin'], item['first_name_latin'], item['position_latin']), ('Farmonov', '', ''))
        self.assertEqual(item['full_name_latin'], 'Farmonov Азамат')

    def test_the_browser_script_keeps_dictionary_values_final(self):
        """latin.js: луғатдаги қиймат қайта ўгирилмайди, X_latin бўш бўлса ҳам жуфт луғатга тушади (кириллчасича)."""
        source = LATIN_JS.read_text(encoding='utf-8')

        self.assertIn('latin = squeeze(latin) || cyrillic;', source)
        self.assertIn("key.slice(-6) === '_latin' && typeof data[key.slice(0, -6)] === 'string'", source)
        self.assertIn('toLatin(text.slice(last, match.index)) + (value === undefined ? toLatin(match[0]) : value)', source)
        # Кириллча маълумот ўгирилгандан кейин ҳам қолади: атрибут фақат ўзгарса ёзилади, акс ҳолда MutationObserver
        # ўзини ўзи чақириб, саҳифа қотади.
        self.assertIn('if (converted !== value) {\n                element.setAttribute(name, converted);', source)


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

    HEADERS = [TABEL_HEADER] + [field.latin_header for field in LATIN_FIELDS]
    LATIN = ['Akbar', 'Fazilov', 'Alişer öğli', '4-sex', 'Boboyev B.B.', 'Laboratoriya', 'Slesar', 'Mutaxassis', 'Texnik xodimlar', 'Smenada']

    def post(self, rows, dry_run=False):
        return self.api.post(IMPORT_URL, {'excel_file': xlsx(rows), 'dry_run': 'true' if dry_run else 'false'}, format='multipart')

    def akbar_row(self, **latin):
        return ['005400'] + [latin.get(field.key, value) for field, value in zip(LATIN_FIELDS, self.LATIN)]

    def test_the_file_has_only_the_tabel_and_latin_columns(self):
        self.assertEqual([field.label for field in LATIN_FIELDS], [
            'Исм', 'Фамилия', 'Отасининг исми', 'Цех', 'Цех раҳбари', 'Бўлим', 'Лавозим',
            'Лавозим тоифаси', 'Ходимлар тоифаси', 'Иш тартиби',
        ])
        self.assertEqual(self.HEADERS[:3], ['Табель рақами', 'Исм (лотин)', 'Фамилия (лотин)'])
        self.assertEqual(len(self.HEADERS), 1 + len(LATIN_FIELDS))

    def test_only_a_header_with_the_word_latin_is_read(self):
        for spelling in ('Бўлим (лотин)', 'bolim_lotin', "Bo'lim lotincha", 'BÖLIM (LOTIN)', 'Бўлим лотинча'):
            key, script = parse_header(spelling)
            self.assertEqual((FIELD_BY_KEY[key].key, script), ('section', SCRIPT_LATIN), spelling)
        for spelling in ('Бўлим', 'Бўлим (кирилл)', 'bolim_krill', 'Bölim kirillcha', 'Отдел'):
            key, script = parse_header(spelling)
            self.assertEqual((FIELD_BY_KEY[key].key, script), ('section', SCRIPT_CYRILLIC), spelling)
        self.assertEqual(parse_header('ism_lotin'), parse_header('Исм (лотин)'))
        self.assertEqual(parse_header('Sex rahbari (lotin)'), parse_header('Цех раҳбари (лотин)'))
        self.assertEqual(parse_header('Табель рақами (мажбурий)')[0], parse_header('Tabel raqami')[0])

    def test_dry_run_checks_the_file_and_saves_nothing(self):
        response = self.post([self.HEADERS + ['Жинси'], self.akbar_row() + ['Эркак']], dry_run=True)

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual((payload['rows'], payload['matched']), (1, 1))
        self.assertEqual(payload['changes'], {
            'employee': 1, 'department': 1, 'section': 1, 'position_category': 1, 'employee_category': 1, 'work_schedule': 1,
        })
        self.assertEqual(payload['automatic_columns'], ['Жинси'])
        self.assertEqual(payload['latin_columns'], self.HEADERS[1:])
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, '')

    def test_import_writes_every_latin_value_to_its_own_place_and_leaves_cyrillic_alone(self):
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

    def test_cyrillic_and_other_columns_are_skipped_and_named(self):
        """Кириллча устунлар («Исм», «Исм (кирилл)») ўқилмайди — кириллча маълумот импортда ҳеч қачон ўзгармайди."""
        response = self.post([
            ['№', 'Табель рақами', 'Исм', 'Исм (кирилл)', 'Исм (лотин)', 'Туғилган сана'],
            [1, '005400', 'Акбаржон', 'Акбаржон', 'Akbar', '01.01.1990'],
        ])

        self.assertEqual(response.status_code, 200, response.content)
        payload = response.json()
        self.assertEqual(payload['latin_columns'], ['Исм (лотин)'])
        self.assertEqual(payload['ignored_columns'], ['№', 'Исм', 'Исм (кирилл)', 'Туғилган сана'])
        self.akbar.refresh_from_db()
        self.assertEqual((self.akbar.first_name, self.akbar.first_name_latin), ('Акбар', 'Akbar'))

    def test_a_file_without_latin_columns_is_refused_with_the_column_names(self):
        response = self.post([['Табель рақами', 'Исм', 'Фамилия'], ['005400', 'Akbar', 'Fazilov']])

        self.assertEqual(response.status_code, 400)
        self.assertIn('«Исм (лотин)»', response.json()['message'])
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, '')

    def test_a_second_import_of_the_same_file_changes_nothing(self):
        self.post([self.HEADERS, self.akbar_row()])

        payload = self.post([self.HEADERS, self.akbar_row()], dry_run=True).json()

        self.assertEqual(sum(payload['changes'].values()), 0)

    def test_empty_cells_and_missing_columns_leave_values_alone(self):
        self.akbar.position_latin = 'Slesar'
        self.akbar.save()

        response = self.post([['Табель рақами', 'Исм (лотин)', 'Лавозим (лотин)'], ['005400', 'Akbar', None]])

        self.assertEqual(response.status_code, 200, response.content)
        self.akbar.refresh_from_db()
        self.assertEqual((self.akbar.first_name_latin, self.akbar.position_latin, self.akbar.last_name_latin), ('Akbar', 'Slesar', ''))

    def test_old_latin_spelling_is_converted_on_import(self):
        response = self.post([['Tabel raqami', 'Otasining ismi (lotin)'], ['005400', "ALISHER O'G'LI"]])

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['converted_old_latin'], 1)
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.surname_latin, 'ALIŞER ÖĞLI')

    def test_a_cyrillic_value_in_a_latin_column_is_an_error_and_nothing_is_saved(self):
        response = self.post([self.HEADERS, self.akbar_row(), ['77', 'Олим']])

        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertEqual([(error['row'], error['tabel_number'], error['column']) for error in errors], [(3, '77', 'Исм (лотин)')])
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, '')   # биринчи қатор ҳам сақланмаган

    def test_one_department_written_two_ways_is_an_error(self):
        response = self.post([['Табель рақами', 'Цех (лотин)'], ['005400', '4-sex'], ['77', '4-Sex']])

        self.assertEqual(response.status_code, 400)
        error = response.json()['errors'][0]
        self.assertEqual((error['row'], error['column']), (2, 'Цех (лотин)'))
        self.assertIn('«4-Цех»', error['message'])
        self.assertIn('«4-sex» (2-қатор)', error['message'])
        self.assertIn('«4-Sex» (3-қатор)', error['message'])

    def test_unknown_tabels_are_reported_and_skipped(self):
        response = self.post([['Табель рақами', 'Исм (лотин)'], ['005400', 'Akbar'], ['999', 'Kimdir']])

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['not_found'], [{'row': 3, 'tabel_number': '999'}])

    def test_a_tabel_that_lost_its_leading_zeros_in_excel_is_still_found(self):
        response = self.post([['Табель рақами', 'Исм (лотин)'], [5400, 'Akbar']])

        self.assertEqual(response.status_code, 200, response.content)
        self.akbar.refresh_from_db()
        self.assertEqual(self.akbar.first_name_latin, 'Akbar')

    def test_duplicate_tabel_rows_are_an_error(self):
        response = self.post([['Табель рақами', 'Исм (лотин)'], ['77', 'Olim'], ['77', 'Olimjon']])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['errors'][0]['row'], 3)

    def test_a_file_without_a_tabel_column_is_refused(self):
        response = self.post([['Исм (лотин)', 'Фамилия (лотин)'], ['Akbar', 'Fazilov']])

        self.assertEqual(response.status_code, 400)
        self.assertIn('Табель рақами', response.json()['message'])

    def test_a_column_given_twice_is_refused(self):
        response = self.post([['Табель рақами', 'Исм (лотин)', 'ism_lotin'], ['005400', 'Akbar', 'Akbar']])

        self.assertEqual(response.status_code, 400)
        self.assertIn('икки марта', response.json()['message'])

    def test_only_admin_and_hr_can_import(self):
        plain = User.objects.create_user(username='latin_plain', password='secret123')
        UserProfile.objects.create(user=plain, role=ROLE_USER)
        api = APIClient()
        api.force_authenticate(user=plain)

        response = api.post(IMPORT_URL, {'excel_file': xlsx([['Табель рақами', 'Исм (лотин)'], ['77', 'Olim']])}, format='multipart')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(api.get(TEMPLATE_URL).status_code, 403)

    def test_the_template_is_an_empty_table_the_user_fills_with_any_tabels(self):
        response = self.api.get(TEMPLATE_URL)

        self.assertEqual(response.status_code, 200)
        workbook = openpyxl.load_workbook(BytesIO(response.content))
        self.assertEqual(workbook.sheetnames, ['Ходимлар', 'Йўриқнома'])
        sheet = workbook['Ходимлар']
        self.assertEqual([list(row) for row in sheet.iter_rows(values_only=True)], [self.HEADERS])   # ходимлар қатори йўқ
        self.assertEqual(sheet.column_dimensions['A'].number_format, '@')   # ёзилган «005400» нинг 0 и йўқолмайди

        # Фойдаланувчи ўзи тўлдиради: исталган табель рақамлари, исталган тартибда.
        sheet.append(['77', 'Olim'])
        sheet.append(['005400', 'Akbar', 'Fazilov'])
        buffer = BytesIO()
        workbook.save(buffer)
        response = self.api.post(IMPORT_URL, {'excel_file': SimpleUploadedFile('t.xlsx', buffer.getvalue())}, format='multipart')

        self.assertEqual(response.status_code, 200, response.content)
        self.akbar.refresh_from_db()
        self.olim.refresh_from_db()
        self.assertEqual((self.akbar.first_name_latin, self.akbar.last_name_latin, self.olim.first_name_latin), ('Akbar', 'Fazilov', 'Olim'))

    def post_workbook(self, workbook, dry_run=False):
        buffer = BytesIO()
        workbook.save(buffer)
        return self.api.post(IMPORT_URL, {'excel_file': SimpleUploadedFile('t.xlsx', buffer.getvalue()),
                                          'dry_run': 'true' if dry_run else 'false'}, format='multipart')

    def test_formatted_empty_rows_below_the_data_are_not_rows(self):
        """2026-12-15: бутун устунлар нусхаланган — 3 минг ходимдан пастда 1 048 576-қаторгача бўш, лекин форматланган
        катаклар (37 MB, nginx 413). Кичикроқ шундай файл «10000 тадан ортиқ қатор» хатосини берарди."""
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(self.HEADERS)
        sheet.append(['005400', 'Akbar'])
        sheet.append(['77', 'Olim'])
        for row in range(4, MAX_ROWS + 100):
            for column in (1, 2):
                sheet.cell(row=row, column=column).number_format = '@'   # қиймати йўқ, фақат формат
        self.assertGreater(sheet.max_row, MAX_ROWS)

        response = self.post_workbook(workbook, dry_run=True)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['rows'], response.json()['matched']), (2, 2))

    def test_empty_rows_between_the_data_keep_the_excel_row_numbers(self):
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(self.HEADERS)
        sheet.append(['005400', 'Akbar'])
        sheet.append([])
        sheet.append([])
        sheet.append(['77', 'Олим'])   # 5-қатор: кириллча — хато

        response = self.post_workbook(workbook, dry_run=True)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual([(error['row'], error['tabel_number']) for error in response.json()['errors']], [(5, '77')])

    def test_a_file_over_the_nginx_limit_is_explained_before_it_is_sent(self):
        limits = {re.search(r'client_max_body_size (\d+)M;', (settings.BASE_DIR / name).read_text(encoding='utf-8')).group(1)
                  for name in ('nginx.conf', 'nginx.standalone.conf')}
        base = (settings.BASE_DIR / 'employees' / 'templates' / 'base.html').read_text(encoding='utf-8')
        self.assertIn(f"const UPLOAD_LIMIT_MB = {limits.pop()};", base)
        self.assertFalse(limits)   # иккала nginx конфигурациясида чегара бир хил
        self.assertIn('response.status === 413 ?', base)   # nginx'нинг HTML саҳифаси ўрнига тушунарли хабар

        page = (settings.BASE_DIR / 'employees' / 'templates' / 'employees_list.html').read_text(encoding='utf-8')
        submit = page[page.index('async function submitLatinImport'):page.index('function renderLatinImportResult')]
        self.assertLess(submit.index('file.size > UPLOAD_LIMIT_MB * 1024 * 1024'), submit.index('apiRequest('))
        self.assertIn('Ctrl+Shift+↓', submit)

    def test_the_page_has_the_button_and_the_column_list(self):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(User.objects.get(username='latin_admin'))

        html = web.get('/employees/').content.decode()

        self.assertIn('onclick="openLatinImportModal()"', html)
        self.assertIn('Excelдан тўлиқ импорт', html)
        self.assertLess(html.index('openLatinImportModalButton'), html.index('openImportModalButton'))   # «Excel импорти» дан чапда
        modal = html[html.index('id="latinImportModal"'):html.index('id="phoneImportModal"')]
        self.assertIn(f'<span data-no-translit>{TABEL_HEADER}</span>', modal)
        for field in LATIN_FIELDS:
            self.assertIn(f'<span data-no-translit>{field.latin_header}</span>', modal)
        self.assertNotIn('(кирилл)', modal)
        self.assertIn('<span data-no-translit>Жинси, Ҳолати</span>', modal)
        self.assertNotIn('автоматик ўгириб', modal)
        self.assertIn(f"apiRequest('{IMPORT_URL.removeprefix('/api')}'", html)
