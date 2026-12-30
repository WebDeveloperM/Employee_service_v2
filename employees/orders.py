"""Ходимнинг буйруқлар тарихи: ишга қабул қилиш → бошқа ишга ўтказишлар → меҳнат шартномасини бекор қилиш.

Ҳар бир буйруқ битта жойда сақланади: қабул қилиш — Employee.hire_order_*, ўтказиш — EmployeeTransfer, бекор қилиш —
EmployeeArchive. Тарих шулардан йиғилади, шунинг учун карточкада буйруқ тўғриланса, тарихда ҳам тўғриланади.
Фақат администратор ва HR саҳифалари учун (partials/order_history_modal.html); API жавобларида йўқ.
"""
from .latin import add_override


def order_history(employee, archive_record=None):
    """Воқеалар, охиргиси биринчи. Қабул қилиш доим бор: буйруғи киритилмаган бўлса, шу ҳолича кўрсатилади."""
    events = [{
        'kind': 'hire',
        'date': employee.date_of_employment,
        'order_number': employee.hire_order_number,
        'order_date': employee.hire_order_date,
    }]
    events += [{
        'kind': 'transfer',
        'order_number': transfer.order_number,
        'order_date': transfer.order_date,
        'transfer': transfer,
        'by': transfer.transferred_by_username,
        'created_at': transfer.created_at,
    } for transfer in employee.transfers.all()]
    if archive_record is not None:
        events.append({
            'kind': 'dismissal',
            'date': archive_record.dismissal_date,
            'order_number': archive_record.order_number,
            'order_date': archive_record.order_date,
            'archive': archive_record,
            'by': archive_record.archived_by_username,
            'created_at': archive_record.created_at,
        })
    return events[::-1]


def order_history_overrides(employee, overrides):
    """Лотин тили: тарихдаги цех, бўлим ва лавозим номларининг лотинчаси (киритилмагани кириллча қолади)."""
    for transfer in employee.transfers.all():
        for name in ('department_name', 'section_name', 'position'):
            for side in ('from', 'to'):
                add_override(overrides, getattr(transfer, f'{side}_{name}'), getattr(transfer, f'{side}_{name}_latin'))
    return overrides
