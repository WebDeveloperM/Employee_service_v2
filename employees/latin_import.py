"""«Excel дан тўлиқ импорт»: ходимлар, цех, бўлим ва рўйхатларнинг лотинча (янги алифбо) номларини Excel дан ёзиш.

Ходим табель рақами бўйича топилади. Файлдаги қийматлар унинг ўз ёзувига эмас, лотинча майдонларига ёзилади:
- Исм, Фамилия, Отасининг исми, Лавозим → Employee.*_latin;
- Цех, Цех раҳбари → ходимнинг цехи (Department.name_latin, boss_full_name_latin);
- Бўлим → ходимнинг бўлими (Section.name_latin);
- Лавозим тоифаси, Ходимлар тоифаси, Иш тартиби → ходимга бириктирилган рўйхат қиймати (name_latin).
Жинси ва Ҳолати лотинчага доим автоматик ўгирилади (Erkak/Ayol, Faol, Mehnat ta'tilida…): файлда бўлса ҳам ўқилмайди.

Бўш катак — ўзгармайди. Кирилл ҳарфли қиймат — хато (файл ўгирилмаган). Эски лотин ёзуви (oʻ, gʻ, sh, ch) янги
алифбога (ö, ğ, ş, ç) ўтказилади. Битта цехнинг ходимлари турли қаторларда цехни турлича ёзган бўлса — хато.
Аввал текширилади (dry_run): битта хато бўлса ҳам ҳеч нарса сақланмайди.
"""
import re
from dataclasses import dataclass
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .latin import has_cyrillic, old_latin_to_new, to_latin
from .models import Department, Employee, EmployeeCategory, PositionCategory, Section, WorkSchedule

MAX_ROWS = 10000
SHOWN_ERRORS = 300
SHOWN_NOT_FOUND = 100
SHEET_NAMES = ('Ходимлар', 'Xodimlar')
TEMPLATE_FILE_NAME = 'Ходимлар_лотин_алифбосида.xlsx'

TARGET_EMPLOYEE = 'employee'


@dataclass(frozen=True)
class LatinColumn:
    key: str
    header: str
    target: str = ''          # '' — табель (калит); employee; department; section; …
    field: str = ''           # кириллча майдон (лотинчаси — field + '_latin')
    max_length: int = 255
    width: int = 22
    aliases: tuple = ()
    hint: str = ''


# Тартиб — «Excel экспорти» билан бир хил (Жинси ва Ҳолатисиз: улар автоматик).
LATIN_COLUMNS = (
    LatinColumn('tabel_number', 'Табель рақами', width=16, aliases=('Табельный номер', 'Табель', 'Tabel'),
                hint='Мажбурий. Ходим шу рақам бўйича топилади.'),
    LatinColumn('first_name', 'Исм', TARGET_EMPLOYEE, 'first_name', width=18, aliases=('Имя',),
                hint='Ходимнинг исми.'),
    LatinColumn('last_name', 'Фамилия', TARGET_EMPLOYEE, 'last_name', width=20,
                hint='Ходимнинг фамилияси.'),
    LatinColumn('surname', 'Отасининг исми', TARGET_EMPLOYEE, 'surname', width=24, aliases=('Отчество',),
                hint='Ходимнинг отасининг исми.'),
    LatinColumn('department', 'Цех', 'department', 'name', width=26, aliases=('Tsex',),
                hint='Ходим цехининг номи: шу цехдаги барча ходимларда бир хил ёзилсин.'),
    LatinColumn('boss_full_name', 'Цех раҳбари', 'department', 'boss_full_name', width=26, aliases=('Руководитель цеха',),
                hint='Ходим цехининг раҳбари (Ф.И.Ш.).'),
    LatinColumn('section', 'Бўлим', 'section', 'name', width=26, aliases=('Отдел', 'Bolim'),
                hint='Ходим бўлимининг номи.'),
    LatinColumn('position', 'Лавозим', TARGET_EMPLOYEE, 'position', max_length=1000, width=34, aliases=('Должность',),
                hint='Ходимнинг лавозими.'),
    LatinColumn('position_category', 'Лавозим тоифаси', 'position_category', 'name', max_length=100, width=20,
                hint='Ходимга бириктирилган лавозим тоифасининг номи.'),
    LatinColumn('employee_category', 'Ходимлар тоифаси', 'employee_category', 'name', max_length=100, width=22,
                hint='Ходимга бириктирилган ходимлар тоифасининг номи.'),
    LatinColumn('work_schedule', 'Иш тартиби', 'work_schedule', 'name', max_length=100, width=22,
                hint='Ходимнинг иш тартиби номи.'),
)
# Файлда бўлиши мумкин, лекин ўқилмайди: лотинчаси доим автоматик.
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


def header_key(value):
    """Сарлавҳа кирилл ёки лотинда (эски ёки янги ёзувда) ёзилган бўлса ҳам бир хил калит: «Бўлим» = «Bo'lim» = «Bölim»."""
    text = re.sub(r'\(.*?\)', ' ', str(value or ''))   # «Исм (лотин)» → «Исм»
    text = old_latin_to_new(to_latin(text)).casefold()
    return re.sub(r'[^0-9a-zöğşç]+', '', text)


HEADER_COLUMNS = {}
for _column in LATIN_COLUMNS:
    for _label in (_column.header, *_column.aliases):
        HEADER_COLUMNS[header_key(_label)] = _column
AUTOMATIC_KEYS = {header_key(label): label for label in (*AUTOMATIC_HEADERS, 'Пол', 'Статус')}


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
    """(сарлавҳа қатори рақами, сарлавҳалар, маълумот қаторлари) — «Ходимлар»/«Xodimlar» варағидан, бўлмаса биринчисидан."""
    try:
        workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
    except Exception as exc:   # openpyxl турли хатолар беради: бузилган zip, xls, csv…
        raise LatinImportError('Excel файлни ўқиб бўлмади: .xlsx форматидаги файлни танланг.') from exc
    try:
        sheet = next((workbook[name] for name in SHEET_NAMES if name in workbook.sheetnames), workbook.worksheets[0])
        rows = list(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()

    for index, row in enumerate(rows):
        if any(_cell_text(cell) for cell in row):
            return index + 1, [_cell_text(cell) for cell in row], rows[index + 1:]
    raise LatinImportError('Файл бўш.')


class LatinImport:
    """Файлни текширади (check) ва ёзади (apply). Хато бўлса, apply чақирилмайди."""

    def __init__(self, header_row, headers, data_rows):
        self.header_row = header_row
        self.errors = []
        self.warnings = []
        self.not_found = []
        self.converted = 0      # эски лотин ёзувидан янгисига ўтказилган қийматлар
        self.rows = 0
        self.columns = {}       # устун индекси → LatinColumn
        self.ignored_headers = []
        self.automatic_headers = []
        self._map_headers(headers)
        if len(data_rows) > MAX_ROWS:
            raise LatinImportError(f'Бир марта импортда {MAX_ROWS} тадан ортиқ қатор юклаб бўлмайди.')
        self.data_rows = data_rows
        # Ёзиладиган қийматлар: (target, pk) → {майдон: {қиймат: [қаторлар]}}
        self.values = {}
        self.objects = {}       # (target, pk) → объект
        self.matched = 0

    # ---- Сарлавҳалар ----
    def _map_headers(self, headers):
        seen = {}
        for index, header in enumerate(headers):
            if not header:
                continue
            key = header_key(header)
            column = HEADER_COLUMNS.get(key)
            if column is None:
                if key in AUTOMATIC_KEYS:
                    self.automatic_headers.append(header)
                else:
                    self.ignored_headers.append(header)
                continue
            if column.key in seen:
                raise LatinImportError(f'«{column.header}» устуни файлда икки марта бор: «{seen[column.key]}» ва «{header}».')
            seen[column.key] = header
            self.columns[index] = column
        if 'tabel_number' not in seen:
            raise LatinImportError('«Табель рақами» устуни топилмади: ходимлар шу рақам бўйича топилади.')
        if len(seen) == 1:
            raise LatinImportError(
                'Файлда лотинча маълумот устунлари йўқ. Сарлавҳалар: ' + ', '.join(column.header for column in LATIN_COLUMNS[1:]) + '.'
            )

    # ---- Текширув ----
    def error(self, row, tabel, column, message):
        self.errors.append({'row': row, 'tabel_number': tabel, 'column': column, 'message': message})

    def check(self):
        employees = self._employees_by_tabel()
        tabel_index = next(index for index, column in self.columns.items() if column.key == 'tabel_number')
        seen_tabels = {}

        for offset, row in enumerate(self.data_rows):
            row_number = self.header_row + 1 + offset
            cells = {index: _cell_text(row[index]) if index < len(row) else '' for index in self.columns}
            if not any(cells.values()):
                continue
            self.rows += 1
            tabel = tabel_text(row[tabel_index]) if tabel_index < len(row) else ''
            if not tabel:
                self.error(row_number, '', 'Табель рақами', 'Табель рақами бўш.')
                continue
            if tabel in seen_tabels:
                self.error(row_number, tabel, 'Табель рақами', f'Табель рақами файлда такрорланмоқда ({seen_tabels[tabel]}-қаторда ҳам бор).')
                continue
            seen_tabels[tabel] = row_number

            employee = employees.get(tabel)
            if employee is None and tabel.isdigit():
                employee = employees.get(('digits', tabel.lstrip('0') or '0'))   # Excel бошидаги 0 ни ташлаб юборган бўлса
            if employee is None:
                self.not_found.append({'row': row_number, 'tabel_number': tabel})
                continue
            self.matched += 1

            for index, column in self.columns.items():
                if column.key == 'tabel_number' or not cells[index]:
                    continue
                value = self._clean(row_number, tabel, column, cells[index])
                if value is not None:
                    self._stage(row_number, tabel, employee, column, value)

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

    def _clean(self, row_number, tabel, column, value):
        if has_cyrillic(value):
            self.error(row_number, tabel, column.header, f'«{value}» — кирилл ҳарфлари бор: қиймат лотин алифбосида ёзилиши керак.')
            return None
        new_value = old_latin_to_new(value)
        if new_value != value:
            self.converted += 1
        if len(new_value) > column.max_length:
            self.error(row_number, tabel, column.header, f'Жуда узун: кўпи билан {column.max_length} белги.')
            return None
        return new_value

    def _stage(self, row_number, tabel, employee, column, value):
        if column.target == TARGET_EMPLOYEE:
            target_object = employee
        else:
            target_object = getattr(employee, column.target)
            if target_object is None:
                label = TARGET_LABELS[column.target]
                self.warnings.append(f'{row_number}-қатор (табель {tabel}): ходимнинг {label}и кўрсатилмаган — «{column.header}» ёзилмади.')
                return
        key = (column.target, target_object.pk)
        self.objects[key] = target_object
        self.values.setdefault(key, {}).setdefault(column, {}).setdefault(value, []).append(row_number)

    def _check_conflicts(self):
        for (target, _pk), fields in self.values.items():
            if target == TARGET_EMPLOYEE:
                continue
            target_object = self.objects[(target, _pk)]
            for column, variants in fields.items():
                if len(variants) < 2:
                    continue
                described = '; '.join(
                    f'«{value}» ({", ".join(str(row) for row in rows[:5])}{"…" if len(rows) > 5 else ""}-қатор)'
                    for value, rows in variants.items()
                )
                first_row = min(row for rows in variants.values() for row in rows)
                self.error(
                    first_row, '', column.header,
                    f'«{getattr(target_object, column.field)}» ({TARGET_LABELS[target]}) учун файлда турлича ёзилган: {described}. '
                    'Битта ёзувини қолдиринг.',
                )

    # ---- Натижа ----
    def changes(self):
        """{target: [(объект, [ўзгарадиган лотинча майдонлар])]} — фақат қиймати ҳақиқатан ўзгарадиганлар."""
        changed = {}
        for key, fields in self.values.items():
            target_object = self.objects[key]
            updated = []
            for column, variants in fields.items():
                value = next(iter(variants))
                latin_field = f'{column.field}_latin'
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
            model.objects.bulk_update([obj for obj, _updated in items], fields, batch_size=500)

    def summary(self, changed):
        counts = {target: len(changed.get(target, [])) for target in (TARGET_EMPLOYEE, *TARGET_MODELS)}
        return {
            'rows': self.rows,
            'matched': self.matched,
            'changes': counts,
            'converted_old_latin': self.converted,
            'columns': [column.header for column in self.columns.values()],
            'ignored_columns': self.ignored_headers,
            'automatic_columns': self.automatic_headers,
            'not_found_count': len(self.not_found),
            'not_found': self.not_found[:SHOWN_NOT_FOUND],
            'warnings': self.warnings[:SHOWN_ERRORS],
            'error_count': len(self.errors),
            'errors': self.errors[:SHOWN_ERRORS],
        }


def latin_value(obj, field):
    """Шаблон учун: базадаги лотинча қиймат, бўлмаса кириллчадан автоматик ўгирилгани."""
    if obj is None:
        return ''
    return getattr(obj, f'{field}_latin', '') or to_latin(getattr(obj, field, '') or '')


HEADER_FILL = PatternFill('solid', fgColor='092482')
KEY_FILL = PatternFill('solid', fgColor='B91C1C')


def build_latin_template():
    """Ҳамма ходимлар билан тўлдирилган шаблон: лотинча қиймат бўлмаса, кириллчадан автоматик ўгирилгани ёзилади —
    фақат хатоларини (масалан, «ALIŞEROVIÇ» → «ALIŞER ÖĞLI») тузатиб, қайта юклаш кифоя."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_NAMES[0]
    for index, column in enumerate(LATIN_COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index, value=column.header)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = KEY_FILL if not column.target else HEADER_FILL
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        dimension = sheet.column_dimensions[get_column_letter(index)]
        dimension.width = column.width
        dimension.number_format = '@'
    sheet.row_dimensions[1].height = 30
    sheet.freeze_panes = 'B2'

    employees = Employee.objects.filter(is_deleted=False).select_related(
        'department', 'section', 'position_category', 'employee_category', 'work_schedule',
    ).order_by('department__sort_order', 'department__name', 'section__name', 'last_name', 'first_name', 'tabel_number')
    for employee in employees.iterator(chunk_size=1000):
        values = []
        for column in LATIN_COLUMNS:
            if not column.target:
                values.append(employee.tabel_number)
            elif column.target == TARGET_EMPLOYEE:
                values.append(latin_value(employee, column.field))
            else:
                values.append(latin_value(getattr(employee, column.target), column.field))
        sheet.append(values)
    for row in sheet.iter_rows(min_row=2, max_col=1):
        row[0].number_format = '@'   # табель — матн: бошидаги 0 сақланади

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
