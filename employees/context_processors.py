from .latin import LANG_LATIN, add_override, directory_overrides, request_lang


def ui_language(request):
    """Сайт тили (es_lang cookie): «Ўзбек (кирилл)» — асосий, «Özbek (lotin)» — браузер матнни янги алифбога ўгиради.

    Лотин тилида саҳифага лотинча номлар луғати қўшилади (кириллча қиймат → базадаги лотинча қиймат): цех, бўлим,
    тоифалар, иш тартиби ва сарлавҳадаги жорий фойдаланувчи исми. Ходимларнинг лотинча исмлари API жавобидан олинади.
    """
    lang = request_lang(request)
    context = {'ui_lang': lang}
    user = getattr(request, 'user', None)
    if lang == LANG_LATIN and user is not None and user.is_authenticated:
        overrides = directory_overrides()
        employee = getattr(user, 'employee', None)
        if employee is not None:
            for field in ('last_name', 'first_name', 'surname'):
                add_override(overrides, getattr(employee, field), getattr(employee, f'{field}_latin'))
        context['latin_overrides'] = overrides
    return context
