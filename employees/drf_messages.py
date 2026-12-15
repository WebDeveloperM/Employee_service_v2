"""DRF ва Django нинг инглизча стандарт хато хабарлари — ўзбекчага (кирилл ёзуви).

Сайт саҳифалари API хатосини фойдаланувчига кўрсатади (base.html: extractApiErrorMessage). Ўзимиз ёзган хабарлар
ўзбекча, лекин DRF ўзиники инглизча берарди: «This field is required.», «Date has wrong format…»,
«No Employee matches the given query.». Лотин тилида latin.js кирилл матнни янги алифбога ўгиради, шунинг учун бу ерда
фақат кирилл нусха бор.

Фақат браузердан (сессия билан) келган сўровларнинг 4xx/5xx жавобида алмашади. Бошқа тизимлар (TB, docflow — сервис
калити ёки Authorization сарлавҳаси билан) хабарларни олдингидек олади: улар `code` га таянади, матнни ўзгартирмаймиз.
"""
import re

from rest_framework.exceptions import ErrorDetail
from rest_framework.renderers import JSONRenderer

CYRILLIC_RE = re.compile(r'[Ѐ-ӿ]')


def _date_format(value):
    """«DD.MM.YYYY, DD/MM/YYYY, YYYY-MM-DD» → «КК.ОО.ЙЙЙЙ, КК/ОО/ЙЙЙЙ, ЙЙЙЙ-ОО-КК» (кун, ой, йил)."""
    return value.replace('YYYY', 'ЙЙЙЙ').replace('MM', 'ОО').replace('DD', 'КК')


# Инглизча шаблон (DRF/Django матни, {ном} ёки %(ном)s ўринлари билан) → ўзбекча шаблон ({ном} — ўша қиймат).
# Ўзбекча шаблон ўрнида функция бўлса, у топилган қийматлар луғатини олади.
MESSAGES = {
    # Тўлдирилмаган майдон
    'This field is required.': 'Бу майдонни тўлдириш мажбурий.',
    'This field may not be null.': 'Бу майдонни тўлдириш мажбурий.',
    'This field may not be blank.': 'Бу майдонни тўлдириш мажбурий.',
    'This field cannot be null.': 'Бу майдонни тўлдириш мажбурий.',
    'This field cannot be blank.': 'Бу майдонни тўлдириш мажбурий.',
    # Матн
    'Not a valid string.': 'Матн киритинг.',
    'Ensure this field has no more than {max_length} characters.': 'Кўпи билан {max_length} та белги киритиш мумкин.',
    'Ensure this field has at least {min_length} characters.': 'Камида {min_length} та белги киритинг.',
    'Ensure this value has at most %(limit_value)d character (it has %(show_value)d).':
        'Кўпи билан {limit_value} та белги киритиш мумкин (ҳозир {show_value} та).',
    'Ensure this value has at most %(limit_value)d characters (it has %(show_value)d).':
        'Кўпи билан {limit_value} та белги киритиш мумкин (ҳозир {show_value} та).',
    'Ensure this value has at least %(limit_value)d character (it has %(show_value)d).':
        'Камида {limit_value} та белги киритинг (ҳозир {show_value} та).',
    'Ensure this value has at least %(limit_value)d characters (it has %(show_value)d).':
        'Камида {limit_value} та белги киритинг (ҳозир {show_value} та).',
    'This value does not match the required pattern.': 'Қиймат талаб қилинган кўринишда эмас.',
    'Enter a valid value.': 'Нотўғри қиймат.',
    'Null characters are not allowed.': 'Матнда рухсат этилмаган белги (NUL) бор.',
    'Surrogate characters are not allowed: U+{code_point:X}.': 'Матнда рухсат этилмаган белги бор: U+{code_point}.',
    'Enter a valid "slug" consisting of letters, numbers, underscores or hyphens.':
        'Фақат ҳарф, рақам, пастки чизиқ ёки дефис киритинг.',
    'Enter a valid "slug" consisting of Unicode letters, numbers, underscores, or hyphens.':
        'Фақат ҳарф, рақам, пастки чизиқ ёки дефис киритинг.',
    'Enter a valid “slug” consisting of letters, numbers, underscores or hyphens.':
        'Фақат ҳарф, рақам, пастки чизиқ ёки дефис киритинг.',
    'Enter a valid “slug” consisting of Unicode letters, numbers, underscores, or hyphens.':
        'Фақат ҳарф, рақам, пастки чизиқ ёки дефис киритинг.',
    'Enter a valid email address.': 'Тўғри электрон почта манзилини киритинг.',
    'Enter a valid URL.': 'Тўғри URL манзилини киритинг.',
    'Enter a valid domain name.': 'Тўғри домен номини киритинг.',
    'Enter a valid IPv4 or IPv6 address.': 'Тўғри IP манзилини киритинг.',
    'Must be a valid UUID.': 'Тўғри UUID киритинг.',
    'Must be a valid boolean.': 'Ҳа ёки йўқ қийматини юборинг.',
    'Value must be valid JSON.': 'Қиймат тўғри JSON бўлиши керак.',
    # Сонлар
    'A valid integer is required.': 'Бутун сон киритинг.',
    'Enter a valid integer.': 'Бутун сон киритинг.',
    'Enter only digits separated by commas.': 'Фақат вергул билан ажратилган рақамларни киритинг.',
    'A valid number is required.': 'Сон киритинг.',
    'Enter a number.': 'Сон киритинг.',
    'String value too large.': 'Қиймат жуда узун.',
    'Integer value too large to convert to float': 'Сон жуда катта.',
    'Ensure this value is greater than or equal to {min_value}.': 'Қиймат {min_value} дан кам бўлмаслиги керак.',
    'Ensure this value is greater than or equal to %(limit_value)s.': 'Қиймат {limit_value} дан кам бўлмаслиги керак.',
    'Ensure this value is less than or equal to {max_value}.': 'Қиймат {max_value} дан ошмаслиги керак.',
    'Ensure this value is less than or equal to %(limit_value)s.': 'Қиймат {limit_value} дан ошмаслиги керак.',
    'Ensure this value is %(limit_value)s (it is %(show_value)s).': 'Қиймат {limit_value} бўлиши керак (ҳозир {show_value}).',
    'Ensure this value is a multiple of step size %(limit_value)s.': 'Қиймат {limit_value} га каррали бўлиши керак.',
    'Ensure that there are no more than {max_digits} digits in total.': 'Жами кўпи билан {max_digits} та рақам киритиш мумкин.',
    'Ensure that there are no more than %(max)s digit in total.': 'Жами кўпи билан {max} та рақам киритиш мумкин.',
    'Ensure that there are no more than %(max)s digits in total.': 'Жами кўпи билан {max} та рақам киритиш мумкин.',
    'Ensure that there are no more than {max_decimal_places} decimal places.':
        'Вергулдан кейин кўпи билан {max_decimal_places} та рақам киритиш мумкин.',
    'Ensure that there are no more than %(max)s decimal place.': 'Вергулдан кейин кўпи билан {max} та рақам киритиш мумкин.',
    'Ensure that there are no more than %(max)s decimal places.': 'Вергулдан кейин кўпи билан {max} та рақам киритиш мумкин.',
    'Ensure that there are no more than {max_whole_digits} digits before the decimal point.':
        'Вергулгача кўпи билан {max_whole_digits} та рақам киритиш мумкин.',
    'Ensure that there are no more than %(max)s digit before the decimal point.':
        'Вергулгача кўпи билан {max} та рақам киритиш мумкин.',
    'Ensure that there are no more than %(max)s digits before the decimal point.':
        'Вергулгача кўпи билан {max} та рақам киритиш мумкин.',
    # Сана ва вақт
    'Date has wrong format. Use one of these formats instead: {format}.':
        lambda found: f'Сана нотўғри киритилган. Шу кўринишда киритинг: {_date_format(found["format"])}.',
    'Datetime has wrong format. Use one of these formats instead: {format}.':
        'Сана ва вақт нотўғри киритилган. Шу кўринишда киритинг: {format}.',
    'Time has wrong format. Use one of these formats instead: {format}.': 'Вақт нотўғри киритилган. Шу кўринишда киритинг: {format}.',
    'Duration has wrong format. Use one of these formats instead: {format}.':
        'Давомийлик нотўғри киритилган. Шу кўринишда киритинг: {format}.',
    'Expected a date but got a datetime.': 'Вақтсиз, фақат сана киритинг.',
    'Expected a datetime but got a date.': 'Санага вақтни ҳам қўшинг.',
    'Datetime value out of range.': 'Сана ва вақт рухсат этилган оралиқдан ташқарида.',
    'Invalid datetime for the timezone "{timezone}".': '«{timezone}» вақт минтақаси учун сана ва вақт нотўғри.',
    'The number of days must be between {min_days} and {max_days}.': 'Кунлар сони {min_days} дан {max_days} гача бўлиши керак.',
    # Рўйхатдан танлаш
    '"{input}" is not a valid choice.': '«{input}» — рўйхатда йўқ қиймат.',
    '"{input}" is not a valid path choice.': '«{input}» — рўйхатда йўқ қиймат.',
    'Value %(value)r is not a valid choice.': '{value} — рўйхатда йўқ қиймат.',
    'Select a valid choice. %(value)s is not one of the available choices.': 'Рўйхатдан танланг: {value} рўйхатда йўқ.',
    'This selection may not be empty.': 'Камида битта қийматни танланг.',
    'This list may not be empty.': 'Рўйхат бўш бўлмаслиги керак.',
    'This dictionary may not be empty.': 'Маълумот бўш бўлмаслиги керак.',
    'Expected a list of items but got type "{input_type}".': 'Қийматлар рўйхати юборилиши керак.',
    'Ensure this field has no more than {max_length} elements.': 'Кўпи билан {max_length} та қиймат бўлиши мумкин.',
    'Ensure this field has at least {min_length} elements.': 'Камида {min_length} та қиймат бўлиши керак.',
    'Expected a dictionary of items but got type "{input_type}".': 'Маълумот нотўғри кўринишда юборилди.',
    'Invalid data. Expected a dictionary, but got {datatype}.': 'Маълумот нотўғри кўринишда юборилди.',
    # Боғланган ёзувлар (цех, бўлим, тоифа …)
    'Invalid pk "{pk_value}" - object does not exist.': 'Танланган ёзув топилмади (ID {pk_value}).',
    'Incorrect type. Expected pk value, received {data_type}.': 'Рўйхатдан танланг: ID рақам бўлиши керак.',
    'Object with {slug_name}={value} does not exist.': '«{value}» топилмади.',
    'Invalid value.': 'Нотўғри қиймат.',
    'Incorrect type. Expected URL string, received {data_type}.': 'Ҳавола нотўғри.',
    'Invalid hyperlink - No URL match.': 'Ҳавола нотўғри.',
    'Invalid hyperlink - Incorrect URL match.': 'Ҳавола нотўғри.',
    'Invalid hyperlink - Object does not exist.': 'Ҳаволадаги ёзув топилмади.',
    # Такрорланмаслик
    '%(model_name)s with this %(field_label)s already exists.': 'Бу қиймат бошқа ёзувда аллақачон бор.',
    'This field must be unique.': 'Бу қиймат бошқа ёзувда аллақачон бор.',
    'The fields {field_names} must make a unique set.': 'Бундай ёзув аллақачон мавжуд.',
    '%(field_label)s must be unique for %(date_field_label)s %(lookup_type)s.': 'Бундай ёзув шу санада аллақачон мавжуд.',
    'This field must be unique for the "{date_field}" date.': 'Бундай ёзув шу санада аллақачон мавжуд.',
    'This field must be unique for the "{date_field}" month.': 'Бундай ёзув шу ойда аллақачон мавжуд.',
    'This field must be unique for the "{date_field}" year.': 'Бундай ёзув шу йилда аллақачон мавжуд.',
    'Constraint “%(name)s” is violated.': 'Маълумот тизим чекловига мос келмайди.',
    # Файллар
    'No file was submitted.': 'Файл юборилмади.',
    'The submitted data was not a file. Check the encoding type on the form.': 'Юборилган маълумот файл эмас.',
    'No filename could be determined.': 'Файл номини аниқлаб бўлмади.',
    'The submitted file is empty.': 'Юборилган файл бўш.',
    'Ensure this filename has at most {max_length} characters (it has {length}).':
        'Файл номи кўпи билан {max_length} та белгидан иборат бўлиши мумкин (ҳозир {length} та).',
    'Upload a valid image. The file you uploaded was either not an image or a corrupted image.':
        'Тасвир файлини юкланг: юборилган файл тасвир эмас ёки бузилган.',
    'File extension “%(extension)s” is not allowed. Allowed extensions are: %(allowed_extensions)s.':
        '«{extension}» кенгайтмали файлга рухсат йўқ. Рухсат этилганлари: {allowed_extensions}.',
    # Сўров, кириш ва ҳуқуқлар
    'Invalid input.': 'Нотўғри маълумот.',
    'A server error occurred.': 'Серверда хато юз берди.',
    'Malformed request.': 'Сўров нотўғри тузилган.',
    'Incorrect authentication credentials.': 'Кириш маълумотлари нотўғри.',
    'Authentication credentials were not provided.': 'Тизимга кирмагансиз ёки сессия тугаган. Саҳифани янгиланг ва қайта киринг.',
    'You do not have permission to perform this action.': 'Бу амални бажаришга ҳуқуқингиз йўқ.',
    'Not found.': 'Топилмади.',
    'Invalid page.': 'Бундай саҳифа йўқ.',
    'Method "{method}" not allowed.': 'Бу манзилда {method} сўрови ишламайди.',
    'Could not satisfy the request Accept header.': 'Сўралган жавоб форматини бериб бўлмайди.',
    'Unsupported media type "{media_type}" in request.': 'Сўров тури қўллаб-қувватланмайди: {media_type}.',
    'Request was throttled.': 'Сўровлар жуда кўп. Бироздан кейин қайта уриниб кўринг.',
    'Request was throttled. Expected available in {wait} second.': 'Сўровлар жуда кўп. {wait} сониядан кейин қайта уриниб кўринг.',
    'Request was throttled. Expected available in {wait} seconds.': 'Сўровлар жуда кўп. {wait} сониядан кейин қайта уриниб кўринг.',
}

# Шаблони йўқ, ичида ўзгарувчан матн бор хабарлар (оддий regex).
PATTERNS = [
    # get_object_or_404: «No Employee matches the given query.»
    (re.compile(r'No .+ matches the given query\.'), 'Сўралган маълумот топилмади.'),
    # SessionAuthentication: «CSRF Failed: CSRF token missing.» — саҳифа узоқ очиқ қолган ёки cookie ўчган.
    (re.compile(r'CSRF Failed: .*', re.S), 'Саҳифа эскирган (хавфсизлик текшируви ўтмади). Саҳифани янгиланг ва қайта уриниб кўринг.'),
    # JSONParser: «JSON parse error - Expecting value: line 1 column 1 (char 0)»
    (re.compile(r'JSON parse error - .*', re.S), 'Сўров нотўғри тузилган (JSON).'),
]

_PLACEHOLDER_RE = re.compile(r'\\\{(\w+)(?::[^}\\]*)?\\\}|%\\\((\w+)\\\)[sdr]')


def _compile(template):
    """Инглизча шаблон → тўлиқ мос келадиган regex: {ном} ва %(ном)s ўрнида исталган матн."""
    pattern = _PLACEHOLDER_RE.sub(lambda match: f'(?P<{match.group(1) or match.group(2)}>.+?)', re.escape(template))
    return re.compile(pattern, re.S)


_COMPILED = [(_compile(english), uzbek) for english, uzbek in MESSAGES.items()] + PATTERNS


def translate_message(text):
    """Инглизча стандарт хабар бўлса — ўзбекча (кирилл) нусхаси; бошқа матн ўзгармайди."""
    if not isinstance(text, str) or not text or CYRILLIC_RE.search(text):
        return text
    stripped = text.strip()
    for pattern, uzbek in _COMPILED:
        match = pattern.fullmatch(stripped)
        if match is None:
            continue
        found = match.groupdict()
        return uzbek(found) if callable(uzbek) else uzbek.format(**found)
    return text


def translate_errors(data):
    """Жавобдаги хато хабарларини (ичма-ич луғат ва рўйхатларда ҳам) ўзбекчага ўгиради. ErrorDetail коди сақланади."""
    if isinstance(data, ErrorDetail):
        translated = translate_message(str(data))
        return data if translated == str(data) else ErrorDetail(translated, code=data.code)
    if isinstance(data, str):
        return translate_message(data)
    if isinstance(data, dict):
        return {key: translate_errors(value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [translate_errors(item) for item in data]
    return data


def is_browser_request(request):
    """Сайт саҳифаларидан келган сўров: сервис калити ва Authorization сарлавҳаси йўқ (TB/docflow улар билан келади)."""
    meta = getattr(request, 'META', {})
    return not meta.get('HTTP_X_EMPLOYEE_SERVICE_KEY') and not meta.get('HTTP_AUTHORIZATION')


class UzbekErrorsJSONRenderer(JSONRenderer):
    """JSONRenderer: браузер сўровининг хато жавобида (4xx/5xx) DRF нинг инглизча хабарлари ўзбекчага ўгирилади."""

    def render(self, data, accepted_media_type=None, renderer_context=None):
        renderer_context = renderer_context or {}
        request = renderer_context.get('request')
        response = renderer_context.get('response')
        if (
            data is not None
            and request is not None
            and response is not None
            and response.status_code >= 400
            and is_browser_request(request)
        ):
            data = translate_errors(data)
        return super().render(data, accepted_media_type, renderer_context)
