"""Меҳнат шартномасини бекор қилиш: ходим ҳамма маълумоти билан архивга («Ҳисобот» бўлими) ўтади."""
from django.db import transaction
from django.db.models import Q

from .models import Employee, EmployeeArchive, EmployeeReplacement, Timekeeper


def is_archived(employee):
    return employee.is_deleted and EmployeeArchive.objects.filter(employee_id=employee.pk).exists()


@transaction.atomic
def archive_employee(employee, *, dismissal_date, order_number, order_date, archived_by_username=''):
    """Ходимни архивга ўтказади. employee — қулфланган (select_for_update) қатор.

    Employee ёзуви ва файллари жойида қолади; is_deleted=True уни рўйхатлар, штат ва бошқа тизимлар API сидан чиқаради
    (штатдаги ўрни шу билан бўшайди). Тизимга кириши ёпилади; табелчилик ва ўринбосарлик тайинловлари олиб ташланади.
    """
    department, section = employee.department, employee.section
    record, _ = EmployeeArchive.objects.update_or_create(employee=employee, defaults={
        'dismissal_date': dismissal_date,
        'order_number': order_number,
        'order_date': order_date,
        'department_name': department.name if department else '',
        'department_name_latin': department.name_latin if department else '',
        'section_name': section.name if section else '',
        'section_name_latin': section.name_latin if section else '',
        'archived_by_username': archived_by_username,
    })
    employee.is_active = False
    employee.is_deleted = True
    employee.save(update_fields=['is_active', 'is_deleted', 'updated_at'])
    if employee.user is not None:
        employee.user.is_active = False   # очиқ сессиялари ҳам шу заҳоти тўхтайди (ModelBackend.get_user)
        employee.user.save(update_fields=['is_active'])
    Timekeeper.objects.filter(employee=employee).delete()
    EmployeeReplacement.objects.filter(Q(employee=employee) | Q(substitute=employee)).delete()
    return record
