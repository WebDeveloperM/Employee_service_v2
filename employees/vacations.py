"""Меҳнат ва ўқув таътиллари, хизмат сафари: буйруқ билан чиқариш, қайтариш ва муддати билан ўзи бошланиб-тугаши.

Рўйхатлар, штат, статистика ва бошқа тизимлар API си Employee.work_status га қарайди, шунинг учун таътил бошланганда ва
тугаганда айнан шу майдон ўзгаради. Серверда режалаштирувчи (cron) йўқ: VacationMiddleware ҳар куни биринчи сўровдан олдин
sync_vacations() ни ишга туширади: сайт ва API да эскирган ҳолат кўринмайди. docflow ходим ҳолатини базадан тўғридан-тўғри
ўқийди — у янги ҳолатни шу биринчи сўровдан кейин кўради.
"""
import logging
import threading
import time

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import audit
from .models import (
    Employee, EmployeeVacation,
    WORK_STATUS_BUSINESS_TRIP, WORK_STATUS_OVER_STAFF, WORK_STATUS_STUDY_LEAVE, WORK_STATUS_VACATION,
)
from .replacements import clear_replacement

logger = logging.getLogger(__name__)
RETRY_SECONDS = 60   # хатодан кейин (масалан, база уланмади) қайта уриниш оралиғи

# Матнлар шу бўлаклардан йиғилади: name + «га» + verb + «иш» («Хизмат сафарига юбориш»), name + «да», short + « бошланиш санаси».
# key — саҳифадаги id лар учун; recall — муддатидан олдин қайтариш тугмаси бор (хизмат сафаридан чақириб олинмайди).
LEAVE_TYPES = {
    WORK_STATUS_VACATION: {
        'key': 'Vacation', 'name': 'Меҳнат таътили', 'short': 'Таътил', 'verb': 'чиқар', 'icon': 'fa-umbrella-beach', 'recall': True,
    },
    WORK_STATUS_STUDY_LEAVE: {
        'key': 'StudyLeave', 'name': 'Ўқув таътили', 'short': 'Таътил', 'verb': 'чиқар', 'icon': 'fa-graduation-cap', 'recall': True,
    },
    WORK_STATUS_BUSINESS_TRIP: {
        'key': 'BusinessTrip', 'name': 'Хизмат сафари', 'short': 'Сафар', 'verb': 'юбор', 'icon': 'fa-plane-departure', 'recall': False,
    },
}


def open_vacations(employee):
    """Ҳали якунланмаган таътиллар: ҳозирги ва олдиндан расмийлаштирилганлари. Ҳар туридан биттадан ошмайди, саналари кесишмайди."""
    return EmployeeVacation.objects.filter(employee=employee, closed_at__isnull=True).order_by('start_date')


def leave_states(employee):
    """Карточка учун ҳар бир таътил тури: LEAVE_TYPES + {'type', 'kind', 'record', 'action'}.

    kind: None — бу таътилда эмас; current — таътилда; planned — буйруғи бор, лекин ҳали бошланмаган; unrecorded —
    «Ҳолати» қўлда (ёки docflow да) танланган, буйруғи ва санаси киритилмаган.
    action — «Меҳнат муносабатлари» даги тугма: grant, return, cancel (бошланмагани) ёки None (хизмат сафари давом этмоқда).
    """
    records = {record.leave_type: record for record in open_vacations(employee)}
    states = []
    for leave_type, texts in LEAVE_TYPES.items():
        record = records.get(leave_type)
        if record is not None:
            kind = 'current' if record.is_started else 'planned'
        else:
            kind = 'unrecorded' if employee.status_key == leave_type else None
        if kind == 'planned':
            action = 'cancel'
        elif kind and texts['recall']:
            action = 'return'
        else:
            action = None if record else 'grant'
        states.append({**texts, 'type': leave_type, 'kind': kind, 'record': record, 'action': action})
    return states


def leave_end_dates(employee_ids):
    """Рўйхатдаги белги учун: {ходим id си: таътилнинг охирги куни}. Буйруғи киритилмаганлар бу ерда йўқ."""
    return dict(EmployeeVacation.objects.filter(
        employee_id__in=employee_ids, closed_at__isnull=True, is_started=True,
    ).values_list('employee_id', 'end_date'))


def _set_status(employee, status):
    employee.work_status = status
    employee.save(update_fields=['work_status', 'updated_at'])


def start_vacation(employee, vacation):
    """Таътил бошланди: «Ҳолати» — «Меҳнат таътилида», «Ўқув таътилида» ёки «Хизмат сафарида»."""
    vacation.is_started = True
    if employee.work_status == WORK_STATUS_OVER_STAFF:
        vacation.previous_status = WORK_STATUS_OVER_STAFF   # вақтинча ҳолат эмас: таътилдан кейин қайтарилади
    vacation.save(update_fields=['is_started', 'previous_status'])
    _set_status(employee, vacation.leave_type)


def close_vacation(vacation, *, returned_date=None, username=''):
    vacation.closed_at = timezone.now()
    vacation.returned_date = returned_date
    vacation.closed_by_username = username
    vacation.save(update_fields=['closed_at', 'returned_date', 'closed_by_username'])


def back_to_work(employee, vacation=None):
    """Ходим яна «Фаол» («св.шт.» бўлган бўлса — ўша), ўринбосари энди керак эмас."""
    _set_status(employee, (vacation.previous_status if vacation else '') or None)
    clear_replacement(employee)


def close_when_status_changed(sender, instance, created, raw=False, **kwargs):
    """Ҳолат бошқа йўл билан ўзгарди (карточкадаги «Ҳолати», docflow, архив): таътил очиқ қолиб кетмасин."""
    if raw or created:
        return
    vacations = EmployeeVacation.objects.filter(employee=instance, closed_at__isnull=True)
    if not instance.is_deleted:
        # Олдиндан расмийлаштирилгани ўз кунида бошланади.
        vacations = vacations.filter(is_started=True).exclude(leave_type=instance.status_key)
    for vacation in vacations:
        vacation.employee = instance
        returned = None if instance.is_deleted or not vacation.is_started else timezone.localdate()
        close_vacation(vacation, returned_date=returned, username=audit.current_username())


# ---- Муддати билан бошланиш ва тугаш ----
def sync_employee(employee_id, today):
    """Қулфлангандан кейин қайта текширилади: бошқа жараён (gunicorn worker) улгурган бўлиши мумкин."""
    with audit.system_context(), transaction.atomic():
        employee = Employee.objects.select_for_update(of=('self',)).get(pk=employee_id)
        works_here = employee.is_active and not employee.is_deleted
        for vacation in open_vacations(employee):   # саналари кесишмайди: аввалгиси ёпилади, кейин кейингиси бошланади
            if not vacation.is_started and works_here and vacation.start_date <= today:
                if vacation.end_date >= today:
                    start_vacation(employee, vacation)
                else:   # бутун таътил давомида сайтга ҳеч ким кирмаган: ҳолатни ўзгартиришга ҳожат қолмаган
                    vacation.is_started = True
                    vacation.save(update_fields=['is_started'])
            if vacation.end_date < today:
                close_vacation(vacation)
                if vacation.is_started and employee.status_key == vacation.leave_type:
                    back_to_work(employee, vacation)


def sync_vacations(today=None):
    """Бугун бошланадиган ва кеча тугаган таътиллар. Ҳаммаси уддаланса — True."""
    today = today or timezone.localdate()
    due = EmployeeVacation.objects.filter(closed_at__isnull=True).filter(
        Q(end_date__lt=today) | Q(is_started=False, start_date__lte=today, employee__is_active=True),
    )
    done = True
    for employee_id in list(due.order_by('employee_id').values_list('employee_id', flat=True).distinct()):
        try:
            sync_employee(employee_id, today)
        except Exception:   # битта ходимдаги хато қолганларини тўхтатмасин
            logger.exception('vacation sync failed: employee=%s', employee_id)
            done = False
    return done


class VacationMiddleware:
    """Ҳар бир жараёнда кунига бир марта — кун алмашгандаги биринчи сўровдан олдин. Қолган сўровларга фақат сана солиштирилади.

    AuditMiddleware дан олдин туради: ўзгаришни тарихга сўров юборган одам эмас, «Сервер» номидан ёзади.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self._lock = threading.Lock()
        self._synced_on = None
        self._retry_at = 0

    def __call__(self, request):
        if self._synced_on != timezone.localdate():
            self._sync()
        return self.get_response(request)

    def _sync(self):
        with self._lock:
            today = timezone.localdate()
            if self._synced_on == today or time.monotonic() < self._retry_at:
                return
            try:
                done = sync_vacations(today)
            except Exception:   # база ишламаяпти: сайтни бунинг учун тўхтатмаймиз
                logger.exception('vacation sync failed')
                done = False
            if done:
                self._synced_on = today
            else:
                self._retry_at = time.monotonic() + RETRY_SECONDS
