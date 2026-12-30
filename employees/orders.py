"""Ходимнинг буйруқлар тарихи: ишга қабул қилиш → ўтказишлар ва таътиллар → шартномани бекор қилиш → қайта қабул қилиш.

Ҳар бир буйруқ битта жойда сақланади: ҳозирги иш даври — Employee.hire_order_* ва EmployeeArchive, олдингилари (қайта қабул
қилинганда) — EmployeePastEmployment, ўтказишлар — EmployeeTransfer, таътиллар — EmployeeVacation. Тарих шулардан
йиғилади, шунинг учун карточкада буйруқ тўғриланса, тарихда ҳам тўғриланади. Фақат администратор ва HR саҳифалари учун
(partials/order_history_modal.html); API жавобларида йўқ.
"""
from .latin import add_override
from .vacations import LEAVE_TYPES


def _hire(employment_date, order_number, order_date, previous):
    """previous — ундан олдинги иш даври: бор бўлса, бу қайта ишга қабул қилиш."""
    event = {'kind': 'hire', 'date': employment_date, 'order_number': order_number, 'order_date': order_date}
    if previous is not None:
        event |= {'kind': 'rehire', 'by': previous.rehired_by_username, 'created_at': previous.created_at}
    return event


def _transfers(transfers):
    return [{
        'kind': 'transfer',
        'order_number': transfer.order_number,
        'order_date': transfer.order_date,
        'transfer': transfer,
        'by': transfer.transferred_by_username,
        'created_at': transfer.created_at,
    } for transfer in transfers]


def _vacations(vacations):
    return [{
        'kind': 'vacation',
        'order_number': vacation.order_number,
        'order_date': vacation.order_date,
        'vacation': vacation,
        'leave': LEAVE_TYPES[vacation.leave_type],
        'by': vacation.granted_by_username,
        'created_at': vacation.created_at,
    } for vacation in vacations]


def _dismissal(record, position, archived_at):
    """record — EmployeeArchive ёки EmployeePastEmployment (буйруқ ва цех/бўлим майдонлари бир хил номланган)."""
    return {
        'kind': 'dismissal',
        'date': record.dismissal_date,
        'order_number': record.order_number,
        'order_date': record.order_date,
        'workplace': {'position': position, 'department': record.department_name, 'section': record.section_name},
        'by': record.archived_by_username,
        'created_at': archived_at,
    }


def order_history(employee, archive_record=None):
    """Воқеалар, охиргиси биринчи. Қабул қилиш доим бор: буйруғи киритилмаган бўлса, шу ҳолича кўрсатилади."""
    events, previous = [], None
    orders = sorted(
        _transfers(employee.transfers.all()) + _vacations(employee.vacations.all()), key=lambda event: event['created_at'],
    )
    for past in employee.past_employments.all():
        events.append(_hire(past.hire_date, past.hire_order_number, past.hire_order_date, previous))
        events += [event for event in orders if event['created_at'] <= past.archived_at]
        orders = [event for event in orders if event['created_at'] > past.archived_at]
        events.append(_dismissal(past, past.position, past.archived_at))
        previous = past
    events.append(_hire(employee.date_of_employment, employee.hire_order_number, employee.hire_order_date, previous))
    events += orders
    if archive_record is not None:
        events.append(_dismissal(archive_record, employee.position, archive_record.created_at))
    return events[::-1]


def order_history_overrides(employee, overrides):
    """Лотин тили: тарихдаги цех, бўлим ва лавозим номларининг лотинчаси (киритилмагани кириллча қолади)."""
    names = ('department_name', 'section_name', 'position')
    for transfer in employee.transfers.all():
        for name in names:
            for side in ('from', 'to'):
                add_override(overrides, getattr(transfer, f'{side}_{name}'), getattr(transfer, f'{side}_{name}_latin'))
    for past in employee.past_employments.all():
        for name in names:
            add_override(overrides, getattr(past, name), getattr(past, f'{name}_latin'))
    return overrides
