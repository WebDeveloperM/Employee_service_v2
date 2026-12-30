"""Данные диаграмм главной страницы: штат и вакансии, возраст, пол.

Только читает базу. Считаются активные (не удалённые) сотрудники — так же, как «занято» в штате.
"""
from collections import Counter

from django.db.models import Count
from django.utils import timezone

from .models import (
    Employee, EmployeeCategory, PositionCategory, WorkSchedule,
    WORK_STATUS_BUSINESS_TRIP, WORK_STATUS_CHILDCARE_LEAVE, WORK_STATUS_OVER_STAFF, WORK_STATUS_SICK_LEAVE, WORK_STATUS_STUDY_LEAVE, WORK_STATUS_VACATION,
)
from .staff import collect_staff_stats, plain_number


# Сайт палитраси (base.html даги --chart-blue ва --accent билан бир хил): кўк ва тўқ сариқ, ёш гуруҳлари учун кўкнинг туслари.
BLUE = '#2a78d6'
LIGHT_BLUE = '#7fb2ec'
DARK_BLUE = '#1b4a96'
ORANGE = '#eb6834'
GRAY = '#94a3b8'

# Рўйхат қийматлари (иш тартиби, лавозим ва ходимлар тоифаси) учун ранглар: сайт палитрасининг кўк ва тўқ сариғи,
# кейин унинг давоми (кўрсатилган тартибда, такрорланмайди). Ранг қийматнинг рўйхатдаги жойига (id тартиби) боғланган:
# қийматда ходим бўлмаса ҳам ранги сақланади, бошқа қиймат қўшилса, мавжудлари қайта бўялмайди.
CATEGORY_COLORS = (BLUE, ORANGE, '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948')
OTHER_COLOR = '#64748b'    # 8 тадан ортиқ қиймат «Бошқалар»га қўшилади: янги ранг ясалмайди
UNSET_LABEL = 'Танланмаган'

# (название, от, до включительно (None — без верхней границы), цвет)
AGE_GROUPS = (
    ('18 ёшгача', 0, 17, GRAY),
    ('18-24 ёш', 18, 24, LIGHT_BLUE),
    ('25-40 ёш', 25, 40, BLUE),
    ('41-60 ёш', 41, 60, DARK_BLUE),
    ('60 ёшдан катта', 61, None, ORANGE),
)


def active_employees():
    return Employee.objects.filter(is_deleted=False, is_active=True)


def count_by(field):
    """Фаол ходимлар сони майдон қиймати бўйича (Counter): санаш базада (GROUP BY), ҳар бир ходим Python га юкланмайди."""
    rows = active_employees().order_by().values(field).annotate(total=Count('id')).values_list(field, 'total')
    return Counter(dict(rows))


def age_on(today, born):
    """Полных лет на дату today."""
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def make_chart(key, title, rows, slices=None, note='', hole=0):
    """rows — строки таблицы под диаграммой; slices — доли круга (по умолчанию все строки); hole — доля отверстия (0 — круг, 0.5 — «бублик»)."""
    return {'key': key, 'title': title, 'rows': rows, 'slices': rows if slices is None else slices, 'note': note, 'hole': hole}


def row(label, value, color=None):
    return {'label': label, 'value': value, 'color': color}


def staff_chart():
    stats = collect_staff_stats()
    # Штат бирлиги дробли бўлиши мумкин (0,5 / 1,25): йиғинди Decimal да, кўрсатишда эса 3 ёки 3.5 (3.00 эмас).
    total = sum(unit['staff'] for unit in stats.own.values())
    vacant = sum(unit['vacant'] for unit in stats.own.values())
    occupied = plain_number(total - vacant)
    total, vacant = plain_number(total), plain_number(vacant)
    occupied_row = row('Банд ўринлар', occupied, BLUE)
    vacant_row = row('Бўш иш ўринлари', vacant, ORANGE)
    return make_chart(
        'staff', 'Штат бирлиги & Бўш иш ўринлари',
        rows=[row('Штат бирлиги', total), occupied_row, vacant_row],
        slices=[occupied_row, vacant_row],
    )


def age_chart(today):
    counts = [0] * len(AGE_GROUPS)
    unknown = 0
    for born, total in count_by('date_of_birth').items():
        age = age_on(today, born) if born else -1
        if age < 0:
            unknown += total
            continue
        for index, (_, low, high, _) in enumerate(AGE_GROUPS):
            if age >= low and (high is None or age <= high):
                counts[index] += total
                break

    # «18 ёшгача» (low == 0) фақат шундай ходим бўлса кўрсатилади; қолган гуруҳлар доим кўринади.
    rows = [row(label, count, color) for (label, low, _, color), count in zip(AGE_GROUPS, counts) if count or low > 0]
    note = f'Туғилган санаси киритилмаган: {unknown}' if unknown else ''
    return make_chart('age', 'Ёш бўйича статистика', rows, note=note)


def gender_chart():
    genders = {'M': 0, 'F': 0}
    unknown = 0
    for gender, total in count_by('gender').items():
        if gender in genders:
            genders[gender] += total
        else:
            unknown += total
    rows = [row('Эркаклар', genders['M'], BLUE), row('Аёллар', genders['F'], ORANGE)]
    note = f'Жинси кўрсатилмаган: {unknown}' if unknown else ''
    return make_chart('gender', 'Эркаклар & Аёллар', rows, note=note)


def status_chart():
    """Тизимдаги ходимлар ҳолати: фаол ходимлар иш ҳолати бўйича (ишда, таътил, хизмат сафари, касаллик, бола парвариши, св.шт.).

    Ходим формасидаги «Ҳолати» дан олинади: work_status бўш (NULL) бўлса — «ишда». «Фаол эмас» ходимлар диаграммага
    кирмайди, лекин жами тушунарли бўлиши учун изоҳда санаб қўйилади.
    """
    counts = count_by('work_status')
    working = sum(count for status, count in counts.items() if not status)   # NULL ва бўш қатор
    rows = [
        row('Ишдаги ходимлар', working, BLUE),
        row('Меҳнат таътилидаги ходимлар', counts[WORK_STATUS_VACATION], ORANGE),
        row('Ўқув таътилидаги ходимлар', counts[WORK_STATUS_STUDY_LEAVE], CATEGORY_COLORS[6]),
        row('Хизмат сафаридаги ходимлар', counts[WORK_STATUS_BUSINESS_TRIP], LIGHT_BLUE),
        row('Касаллик таътилида', counts[WORK_STATUS_SICK_LEAVE], DARK_BLUE),
        row('Бола парваришлаш таътилида', counts[WORK_STATUS_CHILDCARE_LEAVE], GRAY),
        row('св.шт.', counts[WORK_STATUS_OVER_STAFF], CATEGORY_COLORS[2]),
    ]
    inactive = Employee.objects.filter(is_deleted=False, is_active=False).count()
    note = f'Фаол эмас ходимлар (диаграммага кирмайди): {inactive}' if inactive else ''
    return make_chart('status', 'Тизимдаги ходимлар ҳолати', rows, note=note, hole=0.52)


def dictionary_chart(key, title, model, field):
    """Фаол ходимлар рўйхат қиймати бўйича: ҳар бир қиймат (ходими бўлмаса ҳам) жадвалда, танланмаганлар — охирида.

    Жадвал қаторлари йиғиндиси фаол ходимлар сонига тенг («Ходимлар ҳолати» диаграммаси билан бир хил асос).
    """
    counts = count_by(f'{field}_id')
    values = list(model.objects.order_by('id').values_list('id', 'name'))

    rows = [row(name, counts[pk], CATEGORY_COLORS[index]) for index, (pk, name) in enumerate(values[:len(CATEGORY_COLORS)])]
    rest = values[len(CATEGORY_COLORS):]
    if rest:
        rows.append(row('Бошқалар', sum(counts[pk] for pk, _ in rest), OTHER_COLOR))
    if counts[None]:
        rows.append(row(UNSET_LABEL, counts[None], GRAY))
    return make_chart(key, title, rows)


def work_schedule_chart():
    return dictionary_chart('work_schedule', 'Иш тартиби бўйича статистика', WorkSchedule, 'work_schedule')


def position_category_chart():
    return dictionary_chart('position_category', 'Лавозим тоифаси бўйича статистика', PositionCategory, 'position_category')


def employee_category_chart():
    return dictionary_chart('employee_category', 'Ходимлар тоифаси бўйича статистика', EmployeeCategory, 'employee_category')


def build_dashboard_charts(*, include_staff, today=None):
    """Штат — фақат администратор/HR учун (худди штат API си каби).

    Тартиб саҳифадаги қаторларга мос: [штат], ёш, жинс — биринчи қатор; ҳолат ва иш тартиби — иккинчи (50% / 50%);
    лавозим ва ходимлар тоифаси — учинчи (50% / 50%).
    """
    today = today or timezone.localdate()
    charts = [staff_chart()] if include_staff else []
    charts.extend([
        age_chart(today), gender_chart(),
        status_chart(), work_schedule_chart(),
        position_category_chart(), employee_category_chart(),
    ])
    return charts
