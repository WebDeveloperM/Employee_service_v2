"""Бошқа тизимлар учун лотинча маълумот API си (/api/v1/): *_latin майдонлари, тайёр full_name_latin / path_latin,
лотинча қидирув ва ёзиш. Ҳужжат: API_LATIN.md (охирги синф ҳужжат кодга мос эканини текширади).
"""
import json

from django.conf import settings as django_settings
from django.urls import Resolver404, resolve

from .latin import employee_latin_full_name, to_latin
from .models import EMPLOYEE_STATUS_CHOICES, Employee, EmployeeReplacement, PositionCategory, Section, WorkSchedule
from .test_timekeeper_api import ApiTestBase
from .test_timekeepers import make_employee

CYRILLIC_ERROR = 'Лотин алифбосида ёзинг: қийматда кирилл ҳарфлари бор.'


def latin_keys(data):
    """Жавобдаги барча «*_latin» калитлари (ичма-ич объект ва рўйхатларда ҳам)."""
    found = set()
    if isinstance(data, dict):
        for key, value in data.items():
            if key.endswith('_latin'):
                found.add(key)
            found |= latin_keys(value)
    elif isinstance(data, list):
        for item in data:
            found |= latin_keys(item)
    return found


class LatinApiTestBase(ApiTestBase):
    """1-цех: Али (101) — табелчи, Бобур (102) — ходим. Лотинчаси баъзи жойда киритилган, баъзида йўқ."""

    def setUp(self):
        super().setUp()
        self.dept_a.name_latin = '1-Sex Birinçi'
        self.dept_a.boss_full_name, self.dept_a.boss_full_name_latin = 'Болтаев А.И.', 'Boltayev A.I.'
        self.dept_a.save()
        self.dept_a_section.name_latin = 'Yuridik bölim'
        self.dept_a_section.save()
        self.inner = Section.objects.create(department=self.dept_a, name='Ички участка', code='1', parent=self.dept_a_section)
        self.category = PositionCategory.objects.create(name='Синов мутахассиси', name_latin='Sinov mutaxassisi')
        self.schedule = WorkSchedule.objects.create(name='Синов сменаси', name_latin='Sinov smenasi')

        self.ali.first_name_latin, self.ali.last_name_latin, self.ali.position_latin = 'Ali', 'Valiyev', 'Farroş'
        self.ali.save()
        self.bobur.surname = 'Алишерович'
        self.bobur.first_name_latin = 'Şukrulla'   # фамилия ва отасининг исми лотинчаси киритилмаган
        self.bobur.position_latin = 'Boş muhandis'
        self.bobur.section = self.inner
        self.bobur.position_category = self.category
        self.bobur.work_schedule = self.schedule
        self.bobur.save()

    def main(self, path):
        response = self.api.get(f'/api/v1/{path}')
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()


class MainApiTests(LatinApiTestBase):
    def test_an_employee_has_latin_fields_and_ready_full_name_and_section_path(self):
        data = self.main(f'employees/{self.bobur.slug}/')

        self.assertEqual(
            (data['first_name_latin'], data['last_name_latin'], data['surname_latin'], data['position_latin']),
            ('Şukrulla', '', '', 'Boş muhandis'),
        )
        # Тайёр майдонлар: ҳар бир қисмнинг лотинчаси, киритилмаган бўлса кириллчаси (автоматик ўгирилмайди).
        self.assertEqual(data['full_name_latin'], 'Тошев Şukrulla Алишерович')
        self.assertEqual(data['full_name'], 'Тошев Бобур Алишерович')
        self.assertEqual((data['section']['path'], data['section']['path_latin']), ('Юридик бўлим / Ички участка', 'Yuridik bölim / Ички участка'))
        self.assertEqual(data['section']['name_latin'], '')
        self.assertEqual((data['department']['name_latin'], data['department']['boss_full_name_latin']), ('1-Sex Birinçi', 'Boltayev A.I.'))
        self.assertEqual(data['position_category']['name_latin'], 'Sinov mutaxassisi')
        self.assertEqual(data['work_schedule']['name_latin'], 'Sinov smenasi')

    def test_departments_and_sections_have_latin_names_and_paths(self):
        department = self.main(f'departments/{self.dept_a.pk}/')
        section = self.main(f'sections/{self.inner.pk}/')
        sections = {item['id']: item for item in self.main('sections/')}

        self.assertEqual((department['name_latin'], department['boss_full_name_latin']), ('1-Sex Birinçi', 'Boltayev A.I.'))
        self.assertEqual(section['path_latin'], 'Yuridik bölim / Ички участка')
        self.assertEqual(sections[self.dept_a_section.pk]['path_latin'], 'Yuridik bölim')
        self.assertEqual(sections[self.dept_b_section.pk]['path_latin'], 'Бошқа цех бўлими')   # лотинчаси йўқ: кириллчаси

    def test_search_finds_latin_in_the_new_and_the_old_spelling(self):
        def found(query):
            return {item['tabel_number'] for item in self.api.get('/api/v1/employees/', {'search': query, 'no_pagination': 'true'}).json()}

        for query in ('Şukrulla', 'şukrulla', 'ŞUKRULLA', 'Shukrulla', 'shukrulla', 'muhandis', 'Boş muh', 'Bosh muh'):
            with self.subTest(query=query):
                self.assertEqual(found(query), {'102'})
        self.assertEqual(found('Sukrulla'), set())             # махсус ҳарфсиз ёзилган сўз топилмайди
        self.assertEqual(found('Бобур'), {'102'})                # кириллча қидирув аввалгидек
        self.assertEqual(found('Birinçi'), {'101', '102'})       # цех номининг лотинчаси
        self.assertEqual(found('Yuridik'), set())                # Бобур «Ички участка» да (лотинчаси йўқ)

    def test_the_service_key_writes_latin_converting_the_old_spelling_and_refusing_cyrillic(self):
        url = f'/api/v1/employees/{self.bobur.slug}/'

        response = self.api.patch(url, {'surname_latin': "Alisher o'g'li", 'position_latin': 'Bosh muhandis'}, format='json')

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['surname_latin'], response.json()['position_latin']), ('Alişer öğli', 'Boş muhandis'))
        self.assertEqual(response.json()['full_name_latin'], 'Тошев Şukrulla Alişer öğli')
        refused = self.api.patch(url, {'last_name_latin': 'Тошев'}, format='json')
        self.assertEqual((refused.status_code, refused.json()), (400, {'last_name_latin': [CYRILLIC_ERROR]}))
        cleared = self.api.patch(url, {'first_name_latin': ''}, format='json').json()
        self.assertEqual((cleared['first_name_latin'], cleared['full_name_latin']), ('', 'Тошев Бобур Alişer öğli'))
        self.bobur.refresh_from_db()
        self.assertEqual((self.bobur.first_name, self.bobur.last_name, self.bobur.position), ('Бобур', 'Тошев', 'Фаррош'))

    def test_upsert_and_departments_accept_latin(self):
        created = self.api.post('/api/v1/employees/upsert/', {
            'tabel_number': '7001', 'first_name': 'Севара', 'last_name': 'Ғуломова', 'department_id': self.dept_a.pk,
            'first_name_latin': 'Sevara', 'last_name_latin': "G'ulomova",
        }, format='json')
        department = self.api.patch(f'/api/v1/departments/{self.dept_b.pk}/', {'name_latin': '2-Sex Ikkinchi', 'boss_full_name_latin': 'Shodmonov'}, format='json')
        section = self.api.patch(f'/api/v1/sections/{self.inner.pk}/', {'name_latin': 'Ichki uchastka'}, format='json')

        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()['full_name_latin'], 'Ğulomova Sevara')
        self.assertEqual(department.status_code, 200, department.content)
        self.assertEqual((department.json()['name_latin'], department.json()['boss_full_name_latin']), ('2-Sex Ikkinçi', 'Şodmonov'))   # ch → ç
        self.assertEqual(section.status_code, 200, section.content)
        self.assertEqual((section.json()['name_latin'], section.json()['path_latin']), ('Içki uçastka', 'Yuridik bölim / Içki uçastka'))

    def test_face_id_exemptions_have_latin_names_and_latin_search(self):
        listed = self.main('employees/face-id-exemptions/?no_pagination=true&search=Shukrulla')['employees']
        patched = self.api.patch(f'/api/v1/employees/{self.bobur.slug}/face-id-exemption/', {'requires_face_id_checkout': False}, format='json')

        self.assertEqual([item['tabel_number'] for item in listed], ['102'])
        self.assertEqual(
            {key: listed[0][key] for key in ('first_name_latin', 'last_name_latin', 'surname_latin', 'position_latin')},
            {'first_name_latin': 'Şukrulla', 'last_name_latin': '', 'surname_latin': '', 'position_latin': 'Boş muhandis'},
        )
        self.assertEqual(patched.status_code, 200, patched.content)
        self.assertEqual(patched.json()['employee']['full_name_latin'], 'Тошев Şukrulla Алишерович')


class TimekeeperApiLatinTests(LatinApiTestBase):
    def test_the_employee_object_has_latin_fields(self):
        EmployeeReplacement.objects.create(employee=self.bobur, substitute=self.ali)
        self.bobur.work_status = 'vacation'
        self.bobur.save(update_fields=['work_status'])

        data = self.api.get(self.url('employees/102/')).json()

        self.assertEqual(
            {key: data[key] for key in ('first_name_latin', 'last_name_latin', 'surname_latin', 'full_name_latin', 'position_latin', 'status_label_latin')},
            {'first_name_latin': 'Şukrulla', 'last_name_latin': '', 'surname_latin': '', 'full_name_latin': 'Тошев Şukrulla Алишерович',
             'position_latin': 'Boş muhandis', 'status_label_latin': "Mehnat ta'tilida"},
        )
        self.assertEqual(data['department'], {'id': self.dept_a.pk, 'name': '1-Цех Биринчи', 'name_latin': '1-Sex Birinçi'})
        self.assertEqual(
            (data['section']['name_latin'], data['section']['path'], data['section']['path_latin']),
            ('', 'Юридик бўлим / Ички участка', 'Yuridik bölim / Ички участка'),
        )
        self.assertEqual(data['replacement']['full_name_latin'], 'Valiyev Ali')

    def test_reference_and_assignments_have_latin_names(self):
        reference = self.api.get(self.url('reference/')).json()
        info = self.api.get(self.url('')).json()
        assignments = {item['department']['id']: item for item in self.api.get('/api/v1/timekeeper-assignments/').json()['results']}

        self.assertEqual(reference['department']['name_latin'], '1-Sex Birinçi')
        self.assertEqual(
            [(item['name_latin'], item['path_latin']) for item in reference['sections']],
            [('Yuridik bölim', 'Yuridik bölim'), ('', 'Yuridik bölim / Ички участка')],
        )
        self.assertIn({'id': self.category.pk, 'name': 'Синов мутахассиси', 'name_latin': 'Sinov mutaxassisi'}, reference['position_categories'])
        self.assertEqual(
            [(item['value'], item['label_latin']) for item in reference['statuses']],
            [(value, to_latin(label)) for value, label in EMPLOYEE_STATUS_CHOICES],
        )
        self.assertEqual([item['label_latin'] for item in reference['genders']], ['Erkak', 'Ayol'])
        self.assertEqual(
            {key: info['timekeeper'][key] for key in ('full_name_latin', 'position_latin')},
            {'full_name_latin': 'Valiyev Ali', 'position_latin': 'Farroş'},
        )
        self.assertEqual(assignments[self.dept_a.pk]['department']['name_latin'], '1-Sex Birinçi')
        self.assertEqual(assignments[self.dept_b.pk]['department']['name_latin'], '')

        replaced = self.api.put(f'/api/v1/timekeeper-assignments/{self.dept_a.pk}/', {'tabel_number': '102'}, format='json').json()
        self.assertEqual(replaced['replaced']['full_name_latin'], 'Valiyev Ali')
        taken = self.api.put(f'/api/v1/timekeeper-assignments/{self.dept_b.pk}/', {'tabel_number': '102'}, format='json').json()
        self.assertEqual((taken['code'], taken['department']['name_latin']), ('already_timekeeper_elsewhere', '1-Sex Birinçi'))

    def test_patch_writes_latin_with_the_same_rules(self):
        target = self.url('employees/102/')

        response = self.api.patch(target, {'last_name_latin': 'Toshev', 'surname_latin': 'Alisherovich', 'position_latin': ''}, format='json')

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual((data['last_name_latin'], data['surname_latin'], data['position_latin']), ('Toşev', 'Alişeroviç', ''))
        self.assertEqual(data['full_name_latin'], 'Toşev Şukrulla Alişeroviç')
        refused = self.api.patch(target, {'first_name_latin': 'Бобур', 'position': 'Слесарь'}, format='json')
        self.assertEqual((refused.status_code, refused.json()), (400, {'first_name_latin': [CYRILLIC_ERROR]}))
        self.bobur.refresh_from_db()
        self.assertEqual((self.bobur.first_name_latin, self.bobur.position), ('Şukrulla', 'Фаррош'))   # ҳеч нарса сақланмади

    def test_search_finds_latin(self):
        def found(query):
            return [item['tabel_number'] for item in self.api.get(self.url('employees/'), {'search': query}).json()['results']]

        self.assertEqual(found('shukrulla'), ['102'])
        self.assertEqual(found('Şukrulla Тошев'), ['102'])   # ҳар бир сўз ўз майдонидан
        self.assertEqual(found('Farroş'), ['101'])
        self.assertEqual(found('Sukrulla'), [])


class DocumentationMatchesTheCodeTests(LatinApiTestBase):
    """API_LATIN.md кодга мос: ҳар бир лотинча майдон, манзил, ёрлиқ ва хато матни ҳужжатда бор ва тўғри."""

    @staticmethod
    def doc(name):
        return (django_settings.BASE_DIR / name).read_text(encoding='utf-8')

    def responses(self):
        """API нинг ҳамма лотинча майдон қайтарадиган жавоблари: (номи, маълумот)."""
        EmployeeReplacement.objects.create(employee=self.bobur, substitute=self.ali)
        main = [
            ('employees', self.main('employees/?no_pagination=true')),
            ('employee', self.main(f'employees/{self.bobur.slug}/')),
            ('departments', self.main('departments/')),
            ('sections', self.main('sections/')),
            ('face-id-exemptions', self.main('employees/face-id-exemptions/?no_pagination=true')),
            ('face-id-exemption patch', self.api.patch(f'/api/v1/employees/{self.bobur.slug}/face-id-exemption/', {'requires_face_id_checkout': True}, format='json').json()),
        ]
        timekeeper = [
            ('assignments', self.api.get('/api/v1/timekeeper-assignments/').json()),
            ('timekeeper', self.api.get(self.url('')).json()),
            ('reference', self.api.get(self.url('reference/')).json()),
            ('timekeeper employees', self.api.get(self.url('employees/')).json()),
            ('timekeeper employee', self.api.get(self.url('employees/102/')).json()),
            ('assignment put', self.api.put(f'/api/v1/timekeeper-assignments/{self.dept_a.pk}/', {'tabel_number': '102'}, format='json').json()),
            ('assignment conflict', self.api.put(f'/api/v1/timekeeper-assignments/{self.dept_b.pk}/', {'tabel_number': '102'}, format='json').json()),
        ]
        return main, timekeeper

    def test_every_latin_field_the_api_returns_is_documented(self):
        latin_doc, timekeeper_doc = self.doc('API_LATIN.md'), self.doc('API_TIMEKEEPER.md')
        main, timekeeper = self.responses()

        for name, data in main + timekeeper:
            keys = latin_keys(data)
            self.assertTrue(keys, name)
            for key in sorted(keys):
                with self.subTest(response=name, field=key):
                    self.assertIn(f'`{key}`', latin_doc)
        for name, data in timekeeper:
            for key in sorted(latin_keys(data)):
                with self.subTest(response=name, field=key):
                    self.assertIn(f'`{key}`', timekeeper_doc)

    def test_every_documented_route_exists(self):
        docs = self.doc('API_LATIN.md')
        routes = {
            route for route in (
                '/api/v1/employees/', '/api/v1/employees/{slug}/', '/api/v1/departments/', '/api/v1/departments/{id}/',
                '/api/v1/sections/', '/api/v1/sections/{id}/', '/api/v1/employees/face-id-exemptions/',
                '/api/v1/employees/{slug}/face-id-exemption/', '/api/v1/employees/upsert/',
                '/api/v1/employees/base-image-change-logs/', '/api/v1/auth/bnpzid/exchange/',
                '/api/v1/timekeeper/{timekeeper_tabel}/employees/', '/api/v1/timekeeper/{timekeeper_tabel}/employees/{tabel_number}/',
            )
        }
        for route in sorted(routes):
            with self.subTest(route=route):
                self.assertIn(route, docs)
                concrete = route.replace('{slug}', 'x-1').replace('{id}', '1').replace('{timekeeper_tabel}', '101').replace('{tabel_number}', '102')
                try:
                    resolve(concrete)
                except Resolver404:
                    self.fail(f'{route} ҳужжатда бор, лекин кодда йўқ')

    def test_the_documented_labels_and_error_are_what_the_api_says(self):
        docs = self.doc('API_LATIN.md')
        reference = self.api.get(self.url('reference/')).json()
        for item in reference['statuses'] + reference['genders']:
            with self.subTest(value=item['value']):
                self.assertIn(f"| `{item['value']}`", docs)
                self.assertIn(f"| {item['label']} | `{item['label_latin']}` |", docs)
        error = self.api.patch(f'/api/v1/employees/{self.bobur.slug}/', {'first_name_latin': 'Бобур'}, format='json').json()
        self.assertIn(json.dumps(error, ensure_ascii=False), docs)

    def test_the_documented_timekeeper_employee_object_is_what_the_api_returns(self):
        """API_TIMEKEEPER.md 4.5: ходим объектидаги майдонлар — API жавобидагиларнинг ўзи (лотинчалари ҳам)."""
        docs = self.doc('API_TIMEKEEPER.md')
        section = docs[docs.index('### 4.5'):docs.index('## 5.')]
        start = section.index('```json') + len('```json')
        documented = json.loads(section[start:section.index('```', start)])
        real = self.api.get(self.url('employees/102/')).json()

        self.assertEqual(sorted(documented), sorted(real))
        self.assertEqual(sorted(documented['section']), sorted(real['section']))
        self.assertEqual(sorted(documented['department']), sorted(real['department']))

    def test_the_documented_examples_follow_the_rules(self):
        """Мисолдаги тайёр майдонлар қоидага мос: ҳар бир қисм лотинчаси, бўлмаса кириллчаси."""
        docs = self.doc('API_LATIN.md')
        start = docs.index('```json', docs.index('### 4.1')) + len('```json')
        example = json.loads(docs[start:docs.index('```', start)])
        person = Employee(**{key: example[key] for key in (
            'first_name', 'last_name', 'surname', 'first_name_latin', 'last_name_latin', 'surname_latin', 'tabel_number')})

        self.assertEqual(example['full_name_latin'], employee_latin_full_name(person))
        self.assertEqual(example['full_name'], str(person))
        self.assertEqual(sorted(latin_keys(example)), sorted(latin_keys(self.main(f'employees/{self.bobur.slug}/'))))
