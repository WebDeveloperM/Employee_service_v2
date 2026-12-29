"""«Özbek (lotin)» тили: ўгириш қоидалари, лотинча майдонлар, тил танлаш ва «Excelдан тўлиқ импорт».

Сайт матни лотинчага ўгирилади, маълумот (ходим, цех, бўлим, рўйхатлар) эса йўқ: лотинчаси киритилган бўлса — ўша,
бўлмаса кириллчаси.
"""
import json
import re
from decimal import Decimal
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
    Department, Employee, EmployeeCategory, PositionCategory, ROLE_ADMIN, ROLE_USER, Section, StaffPosition, UserProfile, WorkSchedule,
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
        self.client.cookies[LANG_COOKIE] = 'latn'

        html = self.client.get(f'/employees/{employee.slug}/edit/').content.decode()

        self.assertNotIn('data-translit-values', html)
        self.assertIn('id="first_name_latin" value="" placeholder="Лотин алифбосида"', html)
        self.assertNotIn('Akbar', html)   # бўш лотинча майдонга автоматик ўгирилгани таклиф қилинмайди

    def edit_page_employee(self):
        self.department.boss_full_name, self.department.boss_full_name_latin = 'Болтаев А.И.', 'Boltayev A.I.'
        self.department.save()
        return Employee.objects.create(
            first_name='Шукрулла', last_name='Рўзиев', surname='Рахматович', position='Бўлим бошлиғи', tabel_number='7693',
            first_name_latin='Şukrulla', last_name_latin='Röziev', position_latin='Bölim boşliği', department=self.department,
        )

    def test_in_latin_mode_the_edit_page_has_only_latin_names(self):
        """2026-12-15: лотин тилида таҳрирлаш саҳифасининг юқорисида кириллча исм-фамилия турарди («ШУКРУЛЛА»); кейин
        фойдаланувчи пастдаги «Кирилл алифбосида» картасини ҳам олиб ташлатди — лотин тилида фақат лотинча."""
        employee = self.edit_page_employee()
        self.client.cookies[LANG_COOKIE] = 'latn'

        html = self.client.get(f'/employees/{employee.slug}/edit/').content.decode()

        for field in ('first_name', 'last_name', 'surname', 'position'):
            self.assertEqual(html.count(f'id="{field}_latin"'), 1, field)
            self.assertNotIn(f'id="{field}"', html)
        self.assertNotIn('id="otherScriptCard"', html)
        self.assertNotIn('Кирилл алифбосида', html)
        self.assertNotIn('value="Шукрулла"', html)   # сарлавҳадаги тўлиқ исмни latin.js луғат орқали ўгиради
        top = html[html.index('id="employeePageForm"'):html.index('Ходимнинг бўлинмаси')]
        work = html[html.index('Ходимнинг бўлинмаси'):]
        self.assertIn('id="first_name_latin" value="Şukrulla"', top)
        self.assertIn('id="last_name_latin" value="Röziev"', top)
        self.assertIn('id="surname_latin" value=""', top)        # киритилмаган: бўш (кириллчаси автоматик ўгирилмайди)
        self.assertIn('id="position_latin" value="Bölim boşliği"', work)
        self.assertIn('const latinEdit = true;', html)
        self.assertNotIn('data-translit-values', html)
        # saveEmployeePage исмни фақат саҳифада бор бўлса юборади (йўқ майдон учун .value хато берарди). Лавозим алоҳида:
        # у штат жадвалидан танланади (test_employee_staff_position.py).
        save = html[html.index('async function saveEmployeePage'):html.index('async function saveSizeModal')]
        self.assertIn("['first_name', 'last_name', 'surname', 'first_name_latin', 'last_name_latin', 'surname_latin'].forEach", save)
        self.assertNotIn("'tabel_number', 'gender', 'date_of_birth', 'position'", save)

        # Саҳифа юборадиганидек (кириллча исмсиз) сақлаш кириллчани ўзгартирмайди.
        api = APIClient()
        api.force_authenticate(user=self.admin)
        response = api.patch(f'/api/employees/{employee.slug}/', {
            'tabel_number': '7693', 'department_id': self.department.pk, 'boss_full_name': 'Boltayev A.I.',
            'first_name_latin': 'Shukrullo', 'last_name_latin': 'Röziev', 'surname_latin': 'Rahmatoviç', 'position_latin': 'Bosh mutaxassis',
        }, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        employee.refresh_from_db()
        self.assertEqual(
            (employee.first_name, employee.last_name, employee.surname, employee.position),
            ('Шукрулла', 'Рўзиев', 'Рахматович', 'Бўлим бошлиғи'),
        )
        self.assertEqual(
            (employee.first_name_latin, employee.surname_latin, employee.position_latin),
            ('Şukrullo', 'Rahmatoviç', 'Boş mutaxassis'),   # эски ёзув → янги алифбо
        )

    def test_in_cyrillic_mode_the_edit_page_has_only_cyrillic_names(self):
        """2026-12-15: фойдаланувчи кирилл тилидаги «Лотин алифбосида» картасини олиб ташлашни сўради — кирилл тилида
        фақат кириллча. Лотинчаси лотин тилида (юқоридаги майдонлар) ёки Excel орқали киритилади."""
        employee = self.edit_page_employee()

        html = self.client.get(f'/employees/{employee.slug}/edit/').content.decode()

        self.assertIn('id="first_name" value="Шукрулла" required', html)
        self.assertNotIn('id="otherScriptCard"', html)
        self.assertNotIn('>Лотин алифбосида</h4>', html)
        for name in ('first_name', 'last_name', 'surname', 'position'):
            self.assertNotIn(f'id="{name}_latin"', html)
        self.assertNotIn('Şukrulla', html)
        self.assertIn('const latinEdit = false;', html)

        # Саҳифа лотинча майдонларни юбормайди: кириллчани сақлаш киритилган лотинчани ўчирмайди.
        api = APIClient()
        api.force_authenticate(user=self.admin)
        response = api.patch(f'/api/employees/{employee.slug}/', {'first_name': 'Шукрулло', 'position': 'Бош мутахассис'}, format='multipart')
        self.assertEqual(response.status_code, 200, response.content)
        employee.refresh_from_db()
        self.assertEqual((employee.first_name, employee.first_name_latin, employee.position_latin), ('Шукрулло', 'Şukrulla', 'Bölim boşliği'))

    def test_saving_with_the_latin_boss_shown_keeps_the_cyrillic_boss(self):
        """Лотин тилида «Цех раҳбари» майдонида лотинчаси туради ва сақлашда юборилади: цех id билан танланганда сервер
        бу майдонни ёзмаслиги керак, акс ҳолда кириллча раҳбарга лотинча ёзилиб қоларди."""
        employee = self.edit_page_employee()
        api = APIClient()
        api.force_authenticate(user=self.admin)

        response = api.patch(f'/api/employees/{employee.slug}/', {
            'department_id': self.department.pk, 'boss_full_name': 'Boltayev A.I.', 'first_name': 'Шукрулла',
            'first_name_latin': 'Shukrulla',
        }, format='multipart')

        self.assertEqual(response.status_code, 200, response.content)
        self.department.refresh_from_db()
        employee.refresh_from_db()
        self.assertEqual((self.department.boss_full_name, self.department.boss_full_name_latin), ('Болтаев А.И.', 'Boltayev A.I.'))
        self.assertEqual((employee.first_name, employee.first_name_latin), ('Шукрулла', 'Şukrulla'))   # эски ёзув → янги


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


class BothScriptsInEditFormsTests(TestCase):
    """2026-12-15: цех, бўлим, тоифа, иш тартиби ва штат лавозими ойналарида кириллча ва лотинча майдонлар.
    Сайт тилидагиси биринчи туради (partials/script_inputs.html)."""

    POSITIONS_URL = '/api/template/staff/positions/'

    def setUp(self):
        self.admin = make_admin()
        self.web = Client(HTTP_HOST='192.168.101.6')
        self.web.force_login(self.admin)
        self.api = APIClient()
        self.api.force_authenticate(user=self.admin)
        self.department = Department.objects.create(name='1-Цех', name_latin='1-Sex', boss_full_name='Норов Н.И.')

    def page(self, url, lang='cyrl'):
        self.web.cookies[LANG_COOKIE] = lang
        response = self.web.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.content.decode()

    def assert_pair(self, html, input_id, *, latin_first):
        cyrillic, latin = html.index(f'id="{input_id}"'), html.index(f'id="{input_id}Latin"')
        self.assertEqual(html.count(f'id="{input_id}"'), 1, input_id)
        self.assertEqual(html.count(f'id="{input_id}Latin"'), 1, input_id)
        self.assertEqual(latin < cyrillic, latin_first, input_id)

    def test_every_name_input_has_its_latin_twin_and_the_site_language_comes_first(self):
        employee = Employee.objects.create(first_name='Акбар', last_name='Фазилов', tabel_number='L-30', department=self.department)
        pages = {
            '/departments/': ['departmentName', 'departmentBoss', 'sectionName'],
            '/staff/': ['positionName'],
            f'/employees/{employee.slug}/edit/': ['inlineDepartmentName', 'inlineDepartmentBoss', 'inlineSectionName',
                                                  'positionAddName', 'employeeAddName', 'scheduleAddName'],
            '/employees/create/': ['inlineDepartmentName', 'inlineDepartmentBoss', 'inlineSectionName',
                                   'positionAddName', 'employeeAddName', 'scheduleAddName'],
        }
        for url, ids in pages.items():
            for lang, latin_first in (('cyrl', False), ('latn', True)):
                html = self.page(url, lang)
                for input_id in ids:
                    with self.subTest(url=url, lang=lang, input_id=input_id):
                        self.assert_pair(html, input_id, latin_first=latin_first)
                self.assertIn('placeholder="Лотин алифбосида"', html)
                self.assertNotIn('{#', html)   # кўп қаторли {# #} Django'да изоҳ эмас: ойнада матн бўлиб чиқарди

    def test_the_forms_send_the_latin_values(self):
        sources = {
            'departments.html': ["name_latin: document.getElementById('departmentNameLatin').value",
                                 "boss_full_name_latin: document.getElementById('departmentBossLatin').value",
                                 "document.getElementById('departmentNameLatin').value = department.name_latin || ''",
                                 "name_latin: document.getElementById('sectionNameLatin').value",
                                 "document.getElementById('sectionNameLatin').value = section.name_latin || ''"],
            'staff.html': ["name_latin: document.getElementById('positionNameLatin').value",
                           "document.getElementById('positionNameLatin').value = item ? (item.name_latin || '') : ''"],
            'partials/category_modals.html': ["name_latin: document.getElementById(`${kind}AddNameLatin`).value",
                                              'window.Latin?.collect(payload);'],
        }
        for page in ('employee_detail.html', 'employee_create.html'):
            sources[page] = ["name_latin: document.getElementById('inlineDepartmentNameLatin').value",
                             "boss_full_name_latin: document.getElementById('inlineDepartmentBossLatin').value",
                             "name_latin: document.getElementById('inlineSectionNameLatin').value",
                             'window.Latin?.collect(payload);']
        sources['employee_create.html'].append("['first_name_latin', 'last_name_latin', 'surname_latin', 'position_latin'].forEach")
        for name, snippets in sources.items():
            source = (settings.BASE_DIR / 'employees' / 'templates' / name).read_text(encoding='utf-8')
            for snippet in snippets:
                with self.subTest(template=name):
                    self.assertIn(snippet, source)

    def test_the_create_page_puts_the_site_language_on_top(self):
        latin = self.page('/employees/create/', 'latn')
        top = latin[latin.index('id="employeeCreateForm"'):latin.index('id="otherScriptCard"')]
        card = latin[latin.index('id="otherScriptCard"'):latin.index('Ходимнинг бўлинмаси')]
        self.assertIn('id="first_name_latin"', top)
        self.assertNotIn('id="first_name"', top)
        self.assertIn('Кирилл алифбосида', card)
        self.assertIn('id="first_name" required', card)
        self.assertIn('id="position" required', card)
        for name in ('first_name', 'last_name', 'surname', 'position'):
            self.assertEqual((latin.count(f'id="{name}"'), latin.count(f'id="{name}_latin"')), (1, 1), name)

        cyrillic = self.page('/employees/create/')   # кирилл тилида фақат кириллча: лотинча карта йўқ
        self.assertIn('id="first_name" required', cyrillic)
        self.assertNotIn('id="otherScriptCard"', cyrillic)
        for name in ('first_name', 'last_name', 'surname', 'position'):
            self.assertNotIn(f'id="{name}_latin"', cyrillic)
        source = (settings.BASE_DIR / 'employees' / 'templates' / 'employee_create.html').read_text(encoding='utf-8')
        self.assertIn('const field = document.getElementById(id);\n            if (field) {', source.replace('\r\n', '\n'))

    def test_a_new_employee_can_be_created_with_latin_values(self):
        response = self.api.post('/api/employees/', {
            'first_name': 'Олим', 'last_name': 'Каримов', 'tabel_number': 'L-31', 'gender': 'M', 'position': 'Слесарь',
            'first_name_latin': 'Olim', 'last_name_latin': 'Karimov', 'position_latin': 'Slesar', 'department_id': self.department.pk,
        }, format='multipart')

        self.assertEqual(response.status_code, 201, response.content)
        employee = Employee.objects.get(tabel_number='L-31')
        self.assertEqual((employee.first_name, employee.first_name_latin, employee.position_latin), ('Олим', 'Olim', 'Slesar'))

    def test_a_staff_position_keeps_its_latin_name_and_hands_it_to_the_employee(self):
        created = self.api.post(self.POSITIONS_URL, {
            'department_id': self.department.pk, 'name': 'Бош муҳандис', 'name_latin': 'Bosh muhandis',
        }, format='json')
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()['data']['name_latin'], 'Boş muhandis')   # эски ёзув → янги алифбо
        position_id = created.json()['data']['id']

        refused = self.api.put(f'{self.POSITIONS_URL}{position_id}/', {'name': 'Бош муҳандис', 'name_latin': 'Бош'}, format='json')
        self.assertEqual(refused.status_code, 400)   # лотинча майдонда кирилл ҳарфи — хато

        employee = Employee.objects.create(first_name='Акбар', last_name='Фазилов', tabel_number='L-32', position_latin='Eski')
        assigned = self.api.post(f'{self.POSITIONS_URL}{position_id}/employees/', {'employee_id': employee.pk}, format='json')
        self.assertEqual(assigned.status_code, 201, assigned.content)
        self.assertEqual(assigned.json()['position']['name_latin'], 'Boş muhandis')
        employee.refresh_from_db()
        self.assertEqual((employee.position, employee.position_latin), ('Бош муҳандис', 'Boş muhandis'))

        removed = self.api.delete(f'{self.POSITIONS_URL}{position_id}/employees/{employee.pk}/')
        self.assertIn(removed.status_code, (200, 204), removed.content)
        employee.refresh_from_db()
        self.assertEqual((employee.position, employee.position_latin), ('', ''))

    def test_staff_positions_without_latin_show_the_latin_their_employees_already_have(self):
        """2026-12-15: штат саҳифаси лотин тилида кириллча қоларди — StaffPosition.name_latin янги ва бўш. Ходимларнинг
        лавозими эса Excel'дан лотинча киритилган: шу номли штат лавозими уни кўрсатади (автоматик ўгириш эмас)."""
        for position, latin in (('Етакчи мутахассис', 'Yetakçi mutaxassis'), ('етакчи  мутахассис ', 'Yetakçi mutaxassis'),
                                ('Етакчи мутахассис', 'Etakchi'), ('Юрист', 'Yurist')):
            Employee.objects.create(first_name='Ходим', last_name='Бошқа', tabel_number=f'O-{Employee.objects.count()}',
                                    position=position, position_latin=latin)
        specialist = StaffPosition.objects.create(department=self.department, name='Етакчи мутахассис', staff_count=3)
        StaffPosition.objects.create(department=self.department, name='Бўлим бошлиғи', name_latin='Bölim boşliği')
        driver = StaffPosition.objects.create(department=self.department, name='Ҳайдовчи', staff_count=2)

        listed = self.api.get(self.POSITIONS_URL, {'department_id': self.department.pk})

        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertEqual([(item['name'], item['name_latin']) for item in listed.json()['data']], [
            ('Етакчи мутахассис', 'Yetakçi mutaxassis'),   # кўпроқ ходимдагиси; катта-кичик ҳарф ва бўшлиқ фарқ қилмайди
            ('Бўлим бошлиғи', 'Bölim boşliği'),            # ўзида киритилгани
            ('Ҳайдовчи', ''),                              # ҳеч ким киритмаган: кириллчасича қолади
        ])

        newcomer = Employee.objects.create(first_name='Янги', last_name='Ходим', tabel_number='O-new', position='Ишчи', position_latin='Işçi')
        response = self.api.post(f'{self.POSITIONS_URL}{specialist.pk}/employees/', {'employee_id': newcomer.pk}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['position']['name_latin'], 'Yetakçi mutaxassis')
        newcomer.refresh_from_db()
        self.assertEqual(newcomer.position_latin, 'Yetakçi mutaxassis')

        # Ҳеч ким лотинчасини киритмаган лавозимга ўтса — эски лавозимнинг лотинчаси ёпишиб қолмайди.
        response = self.api.post(f'{self.POSITIONS_URL}{driver.pk}/employees/', {'employee_id': newcomer.pk}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        newcomer.refresh_from_db()
        self.assertEqual((newcomer.position, newcomer.position_latin), ('Ҳайдовчи', ''))

    def test_assigning_keeps_the_latin_the_employee_already_has_for_that_position(self):
        """Олдинги ўзгаришда биринчи марта бириктириш (StaffPosition.name_latin бўш) Excel'дан киритилган лотинчани ўчирарди."""
        lawyer = StaffPosition.objects.create(department=self.department, name='Юрист')
        employee = Employee.objects.create(first_name='Олим', last_name='Каримов', tabel_number='O-law', position='юрист', position_latin='Yurist')

        response = self.api.post(f'{self.POSITIONS_URL}{lawyer.pk}/employees/', {'employee_id': employee.pk}, format='json')

        self.assertEqual(response.status_code, 201, response.content)
        employee.refresh_from_db()
        self.assertEqual((employee.position, employee.position_latin), ('Юрист', 'Yurist'))

    def test_changing_the_rate_keeps_the_employees_own_latin(self):
        """Улушни ўзгартириш ходимни ўша лавозимга қайта ёзади: унинг лотинчаси кўпчиликдагига алмашмасин."""
        lawyer = StaffPosition.objects.create(department=self.department, name='Юрист', staff_count=3)
        for index in range(2):
            Employee.objects.create(first_name='Ҳасан', last_name=f'Юристов{index}', tabel_number=f'O-l{index}', position='Юрист', position_latin='Yurist')
        employee = Employee.objects.create(first_name='Олим', last_name='Каримов', tabel_number='O-own', position='Юрист', position_latin='Yurist-maslahatçi')
        self.assertEqual(self.api.post(f'{self.POSITIONS_URL}{lawyer.pk}/employees/', {'employee_id': employee.pk}, format='json').status_code, 201)

        response = self.api.put(f'{self.POSITIONS_URL}{lawyer.pk}/employees/{employee.pk}/', {'staff_rate': '0.5'}, format='json')

        self.assertEqual(response.status_code, 200, response.content)
        employee.refresh_from_db()
        self.assertEqual((employee.staff_rate, employee.position_latin), (Decimal('0.5'), 'Yurist-maslahatçi'))
        # Штатда киритилган лотинча эса ҳаммага бир хил бўлади.
        lawyer.name_latin = 'Yurist'
        lawyer.save(update_fields=['name_latin'])
        self.assertEqual(self.api.put(f'{self.POSITIONS_URL}{lawyer.pk}/employees/{employee.pk}/', {'staff_rate': '1'}, format='json').status_code, 200)
        employee.refresh_from_db()
        self.assertEqual(employee.position_latin, 'Yurist')

    def test_bulk_add_gives_each_employee_the_latin_of_the_position(self):
        lawyer = StaffPosition.objects.create(department=self.department, name='Юрист', staff_count=3)
        Employee.objects.create(first_name='Ҳасан', last_name='Юристов', tabel_number='O-l0', position='Юрист', position_latin='Yurist')
        own = Employee.objects.create(first_name='Олим', last_name='Каримов', tabel_number='O-own', position='юрист', position_latin='Yurist-maslahatçi')
        other = Employee.objects.create(first_name='Вали', last_name='Валиев', tabel_number='O-oth', position='Ҳайдовчи', position_latin='Haydovçi')

        response = self.api.post(f'{self.POSITIONS_URL}{lawyer.pk}/employees/bulk/', {'items': [{'employee_id': own.pk}, {'employee_id': other.pk}]}, format='json')

        self.assertEqual(response.status_code, 201, response.content)
        own.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((own.position, own.position_latin), ('Юрист', 'Yurist-maslahatçi'))
        self.assertEqual((other.position, other.position_latin), ('Юрист', 'Yurist'))
