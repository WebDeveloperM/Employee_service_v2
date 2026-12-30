"""«Excelдан тўлиқ импорт»: ходимлар, цех, бўлим ва рўйхатларнинг лотинча (янги алифбо) ёзувини Excel дан киритиш.

Файлда фақат «Табель рақами» (ноёб — ходим шу бўйича топилади) ва лотинча устунлар: «Исм (лотин)», «Фамилия (лотин)»…
Кириллча маълумот файлда йўқ ва ўзгармайди. Лотинча ёзув қаерга сақланади:
- Исм, Фамилия, Отасининг исми, Лавозим → Employee.*_latin;
- Цех, Цех раҳбари → ходимнинг цехи (Department.name_latin, boss_full_name_latin);
- Бўлим → ходимнинг бўлими (Section.name_latin);
- Лавозим тоифаси, Ходимлар тоифаси, Иш тартиби → ходимга бириктирилган рўйхат қиймати (name_latin).
Шаблон — бўш жадвал (фақат сарлавҳалар): табель рақамларини (базадаги исталган ходимники) ва лотинча ёзувни
фойдаланувчи ўзи ёзади; қаторлар тартиби ва сони исталганча. Лотинча ёзув автоматик ўгириб тўлдирилмайди.
Жинси ва Ҳолати — танланадиган қийматлар (Erkak/Ayol, Faol, Mehnat ta'tilida…): лотинчаси доим тайёр, файлдан ўқилмайди.

Фақат сарлавҳасида «лотин» сўзи бор устунлар ўқилади: «Исм (лотин)» = «ism_lotin» = «Ism lotincha». Қолганлари
(«Исм», «Исм (кирилл)», №, сана…) ўтказиб юборилади ва жавобда номи айтилади.

Бўш катак — ўзгармайди. Лотинча қийматда кирилл ҳарфи бўлса — хато. Эски лотин ёзуви (oʻ, gʻ, sh, ch) янги
алифбога (ö, ğ, ş, ç) ўтказилади. Битта цехнинг ходимлари турли қаторларда цехни турлича ёзган бўлса — хато.
Аввал текширилади (dry_run): битта хато бўлса ҳам ҳеч нарса сақланмайди.
"""
import re
from dataclasses import dataclass
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import audit
from .latin import has_cyrillic, old_latin_to_new, to_latin
from .models import Department, Employee, EmployeeCategory, PositionCategory, Section, WorkSchedule

MAX_ROWS = 10000
SHOWN_ERRORS = 300
SHOWN_NOT_FOUND = 100
SHEET_NAMES = ('Ходимлар', 'Xodimlar')
GUIDE_SHEET_TITLE = 'Йўриқнома'
TEMPLATE_FILE_NAME = 'Ходимлар_лотин_алифбосида.xlsx'

TARGET_EMPLOYEE = 'employee'
SCRIPT_CYRILLIC = 'кирилл'
SCRIPT_LATIN = 'лотин'

TABEL_HEADER = 'Табель рақами'
TABEL_ALIASES = ('Табельный номер', 'Табель', 'Tabel')


@dataclass(frozen=True)
class LatinField:
    key: str
    label: str                # «Исм» → устун «Исм (лотин)»
    target: str               # employee; department; section; …
    field: str                # кириллча майдон (лотинчаси — field + '_latin')
    max_length: int = 255
    width: int = 22
    aliases: tuple = ()
    hint: str = ''

    @property
    def latin_header(self):
        return f'{self.label} ({SCRIPT_LATIN})'


# Тартиб — «Excel экспорти» билан бир хил (Жинси ва Ҳолатисиз).
LATIN_FIELDS = (
    LatinField('first_name', 'Исм', TARGET_EMPLOYEE, 'first_name', width=18, aliases=('Имя',),
               hint='Ходимнинг исми.'),
    LatinField('last_name', 'Фамилия', TARGET_EMPLOYEE, 'last_name', width=20,
               hint='Ходимнинг фамилияси.'),
    LatinField('surname', 'Отасининг исми', TARGET_EMPLOYEE, 'surname', width=24, aliases=('Отчество',),
               hint='Ходимнинг отасининг исми.'),
    LatinField('department', 'Цех', 'department', 'name', width=30, aliases=('Tsex',),
               hint='Ходим цехининг номи: шу цехдаги барча ходимларда бир хил ёзилсин.'),
    LatinField('boss_full_name', 'Цех раҳбари', 'department', 'boss_full_name', width=26, aliases=('Руководитель цеха',),
               hint='Ходим цехининг раҳбари (Ф.И.Ш.).'),
    LatinField('section', 'Бўлим', 'section', 'name', width=30, aliases=('Отдел', 'Bolim'),
               hint='Ходим бўлимининг номи: шу бўлимдаги барча ходимларда бир хил ёзилсин.'),
    LatinField('position', 'Лавозим', TARGET_EMPLOYEE, 'position', max_length=1000, width=34, aliases=('Должность',),
               hint='Ходимнинг лавозими.'),
    LatinField('position_category', 'Лавозим тоифаси', 'position_category', 'name', max_length=100, width=20,
               hint='Ходимга бириктирилган лавозим тоифасининг номи.'),
    LatinField('employee_category', 'Ходимлар тоифаси', 'employee_category', 'name', max_length=100, width=22,
               hint='Ходимга бириктирилган ходимлар тоифасининг номи.'),
    LatinField('work_schedule', 'Иш тартиби', 'work_schedule', 'name', max_length=100, width=22,
               hint='Ходимнинг иш тартиби номи.'),
)
# Файлда бўлиши мумкин, лекин ўқилмайди: лотинчаси доим тайёр (танланадиган қийматлар).
AUTOMATIC_HEADERS = ('Жинси', 'Ҳолати')

TARGET_MODELS = {
    'department': Department,
    'section': Section,
    'position_category': PositionCategory,
    'employee_category': EmployeeCategory,
    'work_schedule': WorkSchedule,
}
TARGET_LABELS = {
    TARGET_EMPLOYEE: 'ходим',
    'department': 'цех',
    'section': 'бўлим',
    'position_category': 'лавозим тоифаси',
    'employee_category': 'ходимлар тоифаси',
    'work_schedule': 'иш тартиби',
}

_LATIN_MARK_RE = re.compile(r'lotin[a-zöğşç]*')
_CYRILLIC_MARK_RE = re.compile(r'kiril[a-zöğşç]*|kril[a-zöğşç]*')


def parse_header(value):
    """(калит, ёзув). Сарлавҳа кирилл ёки лотинда (эски ёки янги ёзувда) бўлса ҳам калит бир хил: «Бўлим» = «Bo'lim» =
    «Bölim». Ёзув — «лотин» сўзи бўлса лотинча (фақат шулар ўқилади), акс ҳолда кириллча: «ism_lotin» → ('ism', лотин)."""
    text = old_latin_to_new(to_latin(str(value or ''))).casefold()
    script = SCRIPT_LATIN if _LATIN_MARK_RE.search(text) else SCRIPT_CYRILLIC
    text = _CYRILLIC_MARK_RE.sub(' ', _LATIN_MARK_RE.sub(' ', text))
    text = re.sub(r'\(.*?\)', ' ', text)   # бошқа изоҳлар: «Табель рақами (мажбурий)» → «Табель рақами»
    return re.sub(r'[^0-9a-zöğşç]+', '', text), script


FIELD_BY_KEY = {}
for _field in LATIN_FIELDS:
    for _label in (_field.label, *_field.aliases):
        FIELD_BY_KEY[parse_header(_label)[0]] = _field
TABEL_KEYS = {parse_header(label)[0] for label in (TABEL_HEADER, *TABEL_ALIASES)}
AUTOMATIC_KEYS = {parse_header(label)[0] for label in (*AUTOMATIC_HEADERS, 'Пол', 'Статус')}


class LatinImportError(Exception):
    """Файлни умуман ўқиб бўлмади (сарлавҳа йўқ, табель устуни йўқ ва ҳ.к.)."""


def _cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return ' '.join(str(value).split())


def tabel_text(value):
    """Табель рақами матн бўлиб: Excel уни сон қилиб сақлаган бўлса ҳам «5400.0» эмас, «5400»."""
    return _cell_text(value)


def read_rows(uploaded_file):
    """(сарлавҳа қатори рақами, сарлавҳалар, маълумот қаторлари) — «Ходимлар»/«Xodimlar» варағидан, бўлмаса биринчисидан.

    Файл охиридаги бўш қаторлар ташланади. Excel'да бутун устунлар нусхаланса, маълумотдан пастдаги бўш, лекин
    форматланган катаклар 1 048 576-қаторгача сақланади: 3 минг ходимли файл 37 MB бўлган (2026-12-15). Улар
    рўйхатга олинмайди (хотира) ва MAX_ROWS чегарасига саналмайди. Ўртадаги бўш қаторлар қолади: қатор рақамлари
    (хато хабарларида) Excel'дагидек бўлсин."""
    try:
        workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
    except Exception as exc:   # openpyxl турли хатолар беради: бузилган zip, xls, csv…
        raise LatinImportError('Excel файлни ўқиб бўлмади: .xlsx форматидаги файлни танланг.') from exc
    header_row, headers, rows, blank = None, None, [], 0
    try:
        sheet = next((workbook[name] for name in SHEET_NAMES if name in workbook.sheetnames), workbook.worksheets[0])
        for number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            if not any(_cell_text(cell) for cell in row):
                blank += 1
                continue
            if headers is None:
                header_row, headers = number, [_cell_text(cell) for cell in row]
            else:
                rows.extend([()] * blank)   # ўртадаги бўш қаторлар: кейинги қаторларнинг рақами силжимасин
                rows.append(row)
            blank = 0
    finally:
        workbook.close()

    if headers is None:
        raise LatinImportError('Файл бўш.')
    return header_row, headers, rows


class LatinImport:
    """Файлни текширади (check) ва ёзади (apply). Хато бўлса, apply чақирилмайди."""

    def __init__(self, header_row, headers, data_rows):
        self.header_row = header_row
        self.errors = []
        self.warnings = []
        self.not_found = []
        self.converted = 0      # эски лотин ёзувидан янгисига ўтказилган қийматлар
        self.rows = 0
        self.tabel_index = None
        self.columns = {}       # устун индекси → LatinField (фақат лотинча устунлар)
        self.ignored_headers = []
        self.automatic_headers = []
        self._map_headers(headers)
        if len(data_rows) > MAX_ROWS:
            raise LatinImportError(f'Бир марта импортда {MAX_ROWS} тадан ортиқ қатор юклаб бўлмайди.')
        self.data_rows = data_rows
        # Ёзиладиган қийматлар: (target, pk) → {LatinField: {қиймат: [қаторлар]}}
        self.values = {}
        self.objects = {}       # (target, pk) → объект
        self.matched = 0

    # ---- Сарлавҳалар ----
    def _map_headers(self, headers):
        seen = {}
        for index, header in enumerate(headers):
            if not header:
                continue
            key, script = parse_header(header)
            if key in TABEL_KEYS:
                if self.tabel_index is not None:
                    raise LatinImportError(f'«{TABEL_HEADER}» устуни файлда икки марта бор: «{headers[self.tabel_index]}» ва «{header}».')
                self.tabel_index = index
                continue
            field = FIELD_BY_KEY.get(key)
            if key in AUTOMATIC_KEYS:
                self.automatic_headers.append(header)
                continue
            if field is None or script != SCRIPT_LATIN:   # кириллча ёзувлар ва бошқа устунлар ўқилмайди
                self.ignored_headers.append(header)
                continue
            if field.key in seen:
                raise LatinImportError(f'«{field.latin_header}» устуни файлда икки марта бор: «{seen[field.key]}» ва «{header}».')
            seen[field.key] = header
            self.columns[index] = field
        if self.tabel_index is None:
            raise LatinImportError(f'«{TABEL_HEADER}» устуни топилмади: ходимлар шу рақам бўйича топилади.')
        if not self.columns:
            raise LatinImportError(
                'Файлда лотинча устунлар йўқ. Сарлавҳалар шундай бўлиши керак: '
                + ', '.join(f'«{field.latin_header}»' for field in LATIN_FIELDS)
                + '. Сарлавҳасида «(лотин)» бўлмаган устунлар ўқилмайди.'
            )

    # ---- Текширув ----
    def error(self, row, tabel, column, message):
        self.errors.append({'row': row, 'tabel_number': tabel, 'column': column, 'message': message})

    def check(self):
        employees = self._employees_by_tabel()
        seen_tabels = {}

        for offset, row in enumerate(self.data_rows):
            row_number = self.header_row + 1 + offset
            cells = {index: _cell_text(row[index]) if index < len(row) else '' for index in self.columns}
            tabel = tabel_text(row[self.tabel_index]) if self.tabel_index < len(row) else ''
            if not tabel and not any(cells.values()):
                continue
            self.rows += 1
            if not tabel:
                self.error(row_number, '', TABEL_HEADER, 'Табель рақами бўш.')
                continue
            if tabel in seen_tabels:
                self.error(row_number, tabel, TABEL_HEADER, f'Табель рақами файлда такрорланмоқда ({seen_tabels[tabel]}-қаторда ҳам бор).')
                continue
            seen_tabels[tabel] = row_number

            employee = employees.get(tabel)
            if employee is None and tabel.isdigit():
                employee = employees.get(('digits', tabel.lstrip('0') or '0'))   # Excel бошидаги 0 ни ташлаб юборган бўлса
            if employee is None:
                self.not_found.append({'row': row_number, 'tabel_number': tabel})
                continue
            self.matched += 1

            for index, field in self.columns.items():
                if not cells[index]:
                    continue
                value = self._clean(row_number, tabel, field, cells[index])
                if value is not None:
                    self._stage(row_number, tabel, employee, field, value)

        self._check_conflicts()
        return not self.errors

    def _employees_by_tabel(self):
        employees = {}
        digits = {}
        queryset = Employee.objects.filter(is_deleted=False).select_related(
            'department', 'section', 'position_category', 'employee_category', 'work_schedule',
        )
        for employee in queryset:
            employees[employee.tabel_number] = employee
            if employee.tabel_number.isdigit():
                digits.setdefault(employee.tabel_number.lstrip('0') or '0', []).append(employee)
        for key, found in digits.items():
            if len(found) == 1:   # «5400» ва «05400» иккаласи бўлса — тахмин қилинмайди
                employees[('digits', key)] = found[0]
        return employees

    @staticmethod
    def _target(employee, field):
        return employee if field.target == TARGET_EMPLOYEE else getattr(employee, field.target)

    def _clean(self, row_number, tabel, field, value):
        if has_cyrillic(value):
            self.error(row_number, tabel, field.latin_header, f'«{value}» — кирилл ҳарфлари бор: қиймат лотин алифбосида ёзилиши керак.')
            return None
        new_value = old_latin_to_new(value)
        if new_value != value:
            self.converted += 1
        if len(new_value) > field.max_length:
            self.error(row_number, tabel, field.latin_header, f'Жуда узун: кўпи билан {field.max_length} белги.')
            return None
        return new_value

    def _stage(self, row_number, tabel, employee, field, value):
        target_object = self._target(employee, field)
        if target_object is None:
            label = TARGET_LABELS[field.target]
            self.warnings.append(f'{row_number}-қатор (табель {tabel}): ходимнинг {label}и кўрсатилмаган — «{field.latin_header}» ёзилмади.')
            return
        key = (field.target, target_object.pk)
        self.objects[key] = target_object
        self.values.setdefault(key, {}).setdefault(field, {}).setdefault(value, []).append(row_number)

    def _check_conflicts(self):
        for (target, _pk), fields in self.values.items():
            if target == TARGET_EMPLOYEE:
                continue
            target_object = self.objects[(target, _pk)]
            for field, variants in fields.items():
                if len(variants) < 2:
                    continue
                described = '; '.join(
                    f'«{value}» ({", ".join(str(row) for row in rows[:5])}{"…" if len(rows) > 5 else ""}-қатор)'
                    for value, rows in variants.items()
                )
                first_row = min(row for rows in variants.values() for row in rows)
                self.error(
                    first_row, '', field.latin_header,
                    f'«{getattr(target_object, field.field)}» ({TARGET_LABELS[target]}) учун файлда турлича ёзилган: {described}. '
                    'Битта ёзувини қолдиринг.',
                )

    # ---- Натижа ----
    def changes(self):
        """{target: [(объект, [ўзгарадиган лотинча майдонлар])]} — фақат қиймати ҳақиқатан ўзгарадиганлар."""
        changed = {}
        for key, fields in self.values.items():
            target_object = self.objects[key]
            updated = []
            for field, variants in fields.items():
                value = next(iter(variants))
                latin_field = f'{field.field}_latin'
                if getattr(target_object, latin_field) != value:
                    setattr(target_object, latin_field, value)
                    updated.append(latin_field)
            if updated:
                changed.setdefault(key[0], []).append((target_object, updated))
        return changed

    def apply(self, changed):
        """Ўзгаришларни ёзади (чақирувчи transaction.atomic ичида). updated_at ўзгармайди: интеграциялар лотинча
        майдонларни ўқимайди, 3000 та ходимни қайта синхронлашга сабаб бўлмасин."""
        for target, items in changed.items():
            model = Employee if target == TARGET_EMPLOYEE else TARGET_MODELS[target]
            fields = sorted({field for _obj, updated in items for field in updated})
            audit.bulk_update(model, [obj for obj, _updated in items], fields)

    def summary(self, changed):
        counts = {target: len(changed.get(target, [])) for target in (TARGET_EMPLOYEE, *TARGET_MODELS)}
        return {
            'rows': self.rows,
            'matched': self.matched,
            'changes': counts,
            'converted_old_latin': self.converted,
            'latin_columns': [field.latin_header for _index, field in sorted(self.columns.items())],
            'ignored_columns': self.ignored_headers,
            'automatic_columns': self.automatic_headers,
            'not_found_count': len(self.not_found),
            'not_found': self.not_found[:SHOWN_NOT_FOUND],
            'warnings': self.warnings[:SHOWN_ERRORS],
            'error_count': len(self.errors),
            'errors': self.errors[:SHOWN_ERRORS],
        }


HEADER_FILL = PatternFill('solid', fgColor='092482')      # лотинча — тўлдириладиган устунлар
KEY_FILL = PatternFill('solid', fgColor='B91C1C')

GUIDE_LINES = (
    ('Лотин алифбосидаги ёзувни киритиш', True),
    ('', False),
    ('1. «Ходимлар» варағига ҳар бир қаторга битта ходим: «Табель рақами» ва лотинча устунлар («Исм (лотин)», «Фамилия (лотин)» …).', False),
    ('2. «Табель рақами» — базадаги ходимнинг табель рақами (ноёб): импорт ходимни шу бўйича топади. Қаторлар тартиби ва сони исталганча.', False),
    ('3. Лотинча устунларни янги лотин алифбосида тўлдиринг (Ö ö, Ğ ğ, Ş ş, Ç ç). Эски ёзув (oʻ, gʻ, sh, ch) ҳам бўлади — ўзи ўтказилади.', False),
    ('4. Бўш катак — ўзгармайди. Кирилл ҳарфли қиймат — хато. Кириллча маълумот импортда ўзгармайди.', False),
    ('5. Цех, бўлим, тоифа ва иш тартиби бир нечта ходимга умумий: улар ҳамма қаторларда бир хил ёзилсин ёки фақат биттасида ёзилсин.', False),
    ('6. Бир табель рақами файлда икки марта бўлмасин. Базада йўқ табель рақами ўтказиб юборилади (рўйхати кўрсатилади).', False),
    ('7. Сайтда «Excelдан тўлиқ импорт» → «Файлни текшириш» → «Импортни бошлаш».', False),
)


def build_latin_template():
    """Бўш жадвал: «Табель рақами» ва лотинча устунлар сарлавҳалари. Қаторларни фойдаланувчи ўзи тўлдиради (базадаги
    исталган ходимнинг табель рақами билан); устунлар матн форматида — «005400» нинг бошидаги 0 йўқолмайди."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_NAMES[0]
    headers = [(TABEL_HEADER, KEY_FILL, 16)] + [(field.latin_header, HEADER_FILL, field.width) for field in LATIN_FIELDS]
    for index, (header, fill, width) in enumerate(headers, start=1):
        cell = sheet.cell(row=1, column=index, value=header)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = fill
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        dimension = sheet.column_dimensions[get_column_letter(index)]
        dimension.width = width
        dimension.number_format = '@'   # матн: «4-5» ёки «005400» сана/сонга айланиб қолмасин
    sheet.row_dimensions[1].height = 32
    sheet.freeze_panes = 'B2'

    guide = workbook.create_sheet(GUIDE_SHEET_TITLE)
    guide.column_dimensions['A'].width = 130
    for line, bold in GUIDE_LINES:
        guide.append([line])
        guide.cell(row=guide.max_row, column=1).font = Font(bold=bold, size=13 if bold else 11)

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
