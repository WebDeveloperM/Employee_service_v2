"""Ўзбек тилининг лотин ёзуви (янги алифбо: Ö ö, Ğ ğ, Ş ş, Ç ç) — сайтнинг «Özbek (lotin)» тили учун.

Сайт матнлари шаблонларда кирилл ёзувида туради; лотин тили танланганда браузер уларни шу қоидалар билан ўгиради
(static/app/latin.js — шу функциянинг JS нусхаси, иккаласи бир хил натижа бериши керак: test_latin.py).
Маълумот (ходим, цех, бўлим ва рўйхатлар) эса автоматик ўгирилмайди: лотинча майдони (*_latin) киритилган бўлса —
ўша, бўлмаса кириллчаси ўзгармай кўрсатилади (latin_overrides луғати).
"""
import re

LANG_COOKIE = 'es_lang'
LANG_CYRILLIC = 'cyrl'
LANG_LATIN = 'latn'

CYRILLIC_RE = re.compile(r'[Ѐ-ӿ]')

_VOWELS = set('аеёиоуэюяўы')
# «е» шу белгилардан кейин «ye» бўлади (сўз бошида ҳам): Мустафоев → Mustafoyev, съезд → s'yezd.
_YE_AFTER = _VOWELS | set('ъь')

_LETTERS = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'ё': 'yo', 'ж': 'j', 'з': 'z', 'и': 'i', 'й': 'y',
    'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'x', 'ч': 'ç', 'ш': 'ş', 'ъ': "'", 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
    'ў': 'ö', 'қ': 'q', 'ғ': 'ğ', 'ҳ': 'h',
    # Рус тилидаги сўзлар учун (ўзбек алифбосида йўқ):
    'ы': 'i', 'щ': 'şç',
}


def has_cyrillic(text):
    return bool(text) and bool(CYRILLIC_RE.search(str(text)))


def _all_caps_word(text, index):
    """«ЁҚУБОВ» → YO, «Ёқубов» → Yo: қўшни ҳарф ҳам катта бўлса, икки ҳарфли товуш тўлиқ катта ёзилади."""
    following = text[index + 1] if index + 1 < len(text) else ''
    if following.isalpha():
        return following.isupper()
    previous = text[index - 1] if index else ''
    return previous.isalpha() and previous.isupper()


def to_latin(text):
    """Ўзбек кирилл ёзувидаги матнни янги лотин алифбосига ўгиради. Кирилл бўлмаган белгилар ўзгармайди."""
    text = '' if text is None else str(text)
    if not CYRILLIC_RE.search(text):
        return text

    result = []
    for index, char in enumerate(text):
        lower = char.lower()
        previous = text[index - 1].lower() if index else ''
        if lower == 'е':
            latin = 'ye' if not previous.isalpha() or previous in _YE_AFTER else 'e'
        elif lower == 'ц':
            latin = 'ts' if previous in _VOWELS else 's'   # Цех → Sex, лицей → litsey
        else:
            latin = _LETTERS.get(lower)
            if latin is None:
                result.append(char)
                continue
        if char != lower and latin:
            latin = latin.upper() if len(latin) > 1 and _all_caps_word(text, index) else latin[0].upper() + latin[1:]
        result.append(latin)
    return ''.join(result)


_APOSTROPHES = "'‘’ʻʼ`´"
_OLD_LATIN_RE = re.compile(r'([OoGg])[' + re.escape(_APOSTROPHES) + r']|([SsCc])[Hh]')
_OLD_LATIN_LETTERS = {'O': 'Ö', 'o': 'ö', 'G': 'Ğ', 'g': 'ğ', 'S': 'Ş', 's': 'ş', 'C': 'Ç', 'c': 'ç'}


def old_latin_to_new(text):
    """Эски лотин ёзуви (oʻ, gʻ, sh, ch) → янги алифбо (ö, ğ, ş, ç): «ALISHER O'G'LI» → «ALIŞER ÖĞLI»."""
    text = '' if text is None else str(text)
    return _OLD_LATIN_RE.sub(lambda match: _OLD_LATIN_LETTERS[match.group(1) or match.group(2)], text)


def clean_latin_value(value):
    """Лотинча майдон учун: ортиқча бўшлиқ олинади, эски ёзув янги алифбога ўтади; кирилл ҳарфи бўлса — ValueError."""
    value = ' '.join(str(value or '').split())
    if has_cyrillic(value):
        raise ValueError('Лотин алифбосида ёзинг: қийматда кирилл ҳарфлари бор.')
    return old_latin_to_new(value)


def search_variants(text):
    """Қидирув сўзи ва унинг янги алифбодаги шакли: «Shukrulla» → [«Shukrulla», «Şukrulla»].

    Лотинча майдонлар янги алифбода сақланади (clean_latin_value), шунинг учун эски ёзувдаги (sh, ch, oʻ, gʻ) сўз ҳам
    топилсин. Кирилл сўз ўзгармайди.
    """
    text = ' '.join(str(text or '').split())
    if not text:
        return []
    variants = [text]
    if not has_cyrillic(text):
        converted = old_latin_to_new(text)
        if converted != text:
            variants.append(converted)
    return variants


def request_lang(request):
    return LANG_LATIN if request is not None and request.COOKIES.get(LANG_COOKIE) == LANG_LATIN else LANG_CYRILLIC


def employee_latin_full_name(employee):
    """Ходимнинг лотин тилида кўринадиган тўлиқ исми (Employee.__str__ тартибида): лотинча майдон бўш бўлса — кириллчаси
    (маълумот автоматик ўгирилмайди)."""
    parts = [
        getattr(employee, f'{field}_latin', '') or getattr(employee, field, '') or ''
        for field in ('last_name', 'first_name', 'surname')
    ]
    return ' '.join(part for part in parts if part).strip() or employee.tabel_number


def add_override(overrides, cyrillic, latin):
    """Луғатга: кириллча қиймат → лотинчаси. Лотинчаси киритилмаган бўлса — ўзи (сайтда кириллчасича қолади), лекин
    бошқа ёзувдаги бир хил матннинг киритилган лотинчаси ўрнини эгалламайди."""
    cyrillic = ' '.join(str(cyrillic or '').split())
    latin = ' '.join(str(latin or '').split())
    if len(cyrillic) < 2 or not has_cyrillic(cyrillic):
        return
    if latin:
        overrides[cyrillic] = latin
    else:
        overrides.setdefault(cyrillic, cyrillic)


def employee_overrides(employee, overrides=None):
    """Сервер чизадиган саҳифалар учун: ходимнинг кириллча майдонлари → лотинча қийматлари."""
    overrides = {} if overrides is None else overrides
    if employee is None:
        return overrides
    for field in ('last_name', 'first_name', 'surname', 'position'):
        add_override(overrides, getattr(employee, field, ''), getattr(employee, f'{field}_latin', ''))
    for relation in ('department', 'section', 'position_category', 'employee_category', 'work_schedule'):
        related = getattr(employee, relation, None)
        if related is not None:
            add_override(overrides, related.name, related.name_latin)
    department = getattr(employee, 'department', None)
    if department is not None:
        add_override(overrides, department.boss_full_name, department.boss_full_name_latin)
    return overrides


def directory_overrides(overrides=None):
    """Цех, бўлим, тоифалар ва иш тартиби номлари (улар кам): ҳар бир саҳифада фильтр, дарахт ва диаграммалар учун."""
    from .models import Department, EmployeeCategory, PositionCategory, Section, WorkSchedule

    overrides = {} if overrides is None else overrides
    for model in (Section, PositionCategory, EmployeeCategory, WorkSchedule):
        for name, name_latin in model.objects.values_list('name', 'name_latin'):
            add_override(overrides, name, name_latin)
    for name, name_latin, boss, boss_latin in Department.objects.values_list(
        'name', 'name_latin', 'boss_full_name', 'boss_full_name_latin',
    ):
        add_override(overrides, name, name_latin)
        add_override(overrides, boss, boss_latin)
    return overrides
