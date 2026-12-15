from .latin import LANG_LATIN, directory_overrides, employee_overrides, request_lang


def ui_language(request):
    """Сайт тили (es_lang cookie): «Ўзбек (кирилл)» — асосий, «Özbek (lotin)» — браузер сайт матнини янги алифбога ўгиради.

    Лотин тилида саҳифага маълумот луғати қўшилади (кириллча қиймат → базадаги лотинча қиймати, киритилмаган бўлса —
    ўзи: маълумот автоматик ўгирилмайди): цех, бўлим, тоифалар, иш тартиби ва сарлавҳадаги жорий фойдаланувчи
    (ходим бўлса — унинг исми, лавозими). Бошқа ходимларники API жавобидан олинади.
    """
    lang = request_lang(request)
    context = {'ui_lang': lang}
    user = getattr(request, 'user', None)
    if lang == LANG_LATIN and user is not None and user.is_authenticated:
        context['latin_overrides'] = employee_overrides(getattr(user, 'employee', None), directory_overrides())
    return context
