"""«Қайта ишга қабул қилиш» API си (архив карточкаси учун). Фақат администратор ва HR. Тарих — orders.py."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .archive_views import PastDateField
from .models import Employee, EmployeePastEmployment
from .permissions import IsAdminOrHrRole, is_admin
from .security import client_ip, security_log
from .serializers import EmployeeSerializer, is_privileged_account
from .staff import DEFAULT_STAFF_RATE
from .transfer_views import TransferSerializer, new_workplace_data


class RehireSerializer(TransferSerializer):
    """Иш жойи ва буйруқ — бошқа ишга ўтказишдаги каби, қўшимча ишга қабул қилинган (қайтган) сана."""

    date_of_employment = PastDateField()


def close_employment(employee, record, rehired_by_username):
    """Якунланган иш даврини тарихга кўчиради ва ходимни архивдан чиқаради."""
    EmployeePastEmployment.objects.create(
        employee=employee, hire_date=employee.date_of_employment,
        hire_order_number=employee.hire_order_number, hire_order_date=employee.hire_order_date,
        position=employee.position, position_latin=employee.position_latin,
        archived_at=record.created_at, rehired_by_username=rehired_by_username,
        **{name: getattr(record, name) for name in (
            'department_name', 'department_name_latin', 'section_name', 'section_name_latin',
            'dismissal_date', 'order_number', 'order_date', 'archived_by_username',
        )},
    )
    record.delete()


class EmployeeRehireTemplateView(APIView):
    """POST {date_of_employment, order_number, order_date, department_id, section_id, staff_position_id | position, grade}.

    Ходимнинг барча маълумоти (табель, фото, ҳужжатлар) жойида: янги ходим яратилмайди. Логини яна ишлайди.
    """

    permission_classes = [IsAuthenticated, IsAdminOrHrRole]

    def post(self, request, pk, *args, **kwargs):
        serializer = RehireSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            employee = get_object_or_404(
                Employee.objects.select_for_update(of=('self',)).select_related('archive_record', 'user__profile')
                .filter(is_deleted=True, archive_record__isnull=False),
                pk=pk,
            )
            # Қайтган ходимнинг ҳисоби эски роли билан очилади: администратор ёки HR ҳисобини HR очиб юбора олмасин.
            if is_privileged_account(employee.user) and not is_admin(request.user):
                raise PermissionDenied('Администратор ёки HR менежер ходимини фақат администратор қайта қабул қила олади.')
            record = employee.archive_record
            if data['date_of_employment'] < record.dismissal_date:
                raise serializers.ValidationError({'date_of_employment': [
                    f'Ишдан бўшатилган санадан ({record.dismissal_date:%d/%m/%Y}) олдин бўлиши мумкин эмас.',
                ]})
            close_employment(employee, record, request.user.get_username())

            # Сериализаторга ходим иш жойисиз берилади: эски штат ўрни «ўзиники» деб, бўш жойсиз қабул қилинмасин.
            employee.is_deleted = False
            employee.department = employee.section = employee.staff_position = None
            employee.staff_rate = DEFAULT_STAFF_RATE   # улуш олдинги лавозимга тегишли эди
            writer = EmployeeSerializer(employee, data=new_workplace_data(employee, data), partial=True, context={'request': request})
            writer.is_valid(raise_exception=True)
            employee = writer.save(
                is_deleted=False, is_active=True, work_status=None, staff_rate=DEFAULT_STAFF_RATE,
                date_of_employment=data['date_of_employment'], date_of_change_position=None,
                hire_order_number=data['order_number'], hire_order_date=data['order_date'],
            )

        security_log.info('employee rehired: employee=%s tabel=%s username=%r ip=%s',
                          employee.pk, employee.tabel_number, request.user.get_username(), client_ip(request))
        return Response({'success': True, 'message': 'Ходим қайта ишга қабул қилинди', 'data': {'slug': employee.slug}})
