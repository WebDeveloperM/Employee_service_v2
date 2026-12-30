"""Меҳнат ва ўқув таътилига чиқариш, таътилдан қайтариш API си (таҳрирлаш саҳифаси учун). Фақат администратор ва HR."""
from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .archive_views import OrderSerializer, PastDateField
from .models import Employee, EmployeeVacation, LEAVE_TYPE_CHOICES, WORK_STATUS_VACATION
from .permissions import IsAdminOrHrRole
from .security import client_ip, security_log
from .serializers import EMPLOYEE_DATE_INPUT_FORMATS
from .vacations import LEAVE_TYPES, back_to_work, close_vacation, open_vacations, start_vacation

MAX_DAYS = 366   # бундан узоғи — йил нотўғри ёзилган: ходим йиллаб «таътилда» қолиб кетмасин


class VacationDateField(serializers.DateField):
    """Келажакдаги сана ҳам бўлади: таътил буйруғи одатда олдиндан чиқарилади."""

    default_error_messages = {key: PastDateField.default_error_messages[key] for key in ('required', 'null', 'invalid')}

    def __init__(self, **kwargs):
        super().__init__(input_formats=EMPLOYEE_DATE_INPUT_FORMATS, **kwargs)


class LeaveTypeSerializer(serializers.Serializer):
    leave_type = serializers.ChoiceField(choices=LEAVE_TYPE_CHOICES, default=WORK_STATUS_VACATION)


class VacationSerializer(LeaveTypeSerializer, OrderSerializer):
    start_date = VacationDateField()
    end_date = VacationDateField()   # таътилнинг охирги куни

    def validate(self, attrs):
        start, end, today = attrs['start_date'], attrs['end_date'], timezone.localdate()
        if end < start:
            raise serializers.ValidationError({'end_date': 'Бошланиш санасидан олдин бўлиши мумкин эмас.'})
        if end < today:
            raise serializers.ValidationError({'end_date': 'Бу сана ўтиб кетган: таътил тугаган бўлади.'})
        if start > today + timedelta(days=MAX_DAYS):
            raise serializers.ValidationError({'start_date': 'Йил нотўғри киритилган.'})
        if (end - start).days >= MAX_DAYS:
            raise serializers.ValidationError({'end_date': 'Таътил бир йилдан узун бўлиши мумкин эмас.'})
        return attrs


class ReturnSerializer(LeaveTypeSerializer):
    returned_date = PastDateField(required=False)


def lock_employee(pk):
    return get_object_or_404(
        Employee.objects.select_for_update(of=('self',)).filter(is_deleted=False), pk=pk,
    )


def refuse(message):
    raise serializers.ValidationError({'detail': message})


class EmployeeVacationTemplateView(APIView):
    """POST {leave_type, order_number, order_date, start_date, end_date}. Бошланиши келажакда бўлса, ҳолат ўша куни ўзи ўзгаради."""

    permission_classes = [IsAuthenticated, IsAdminOrHrRole]

    def post(self, request, pk, *args, **kwargs):
        serializer = VacationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            employee = lock_employee(pk)
            if not employee.is_active:
                refuse('Ходим «Фаол эмас»: уни таътилга чиқариб бўлмайди.')
            for other in open_vacations(employee):
                period = f'{other.start_date:%d/%m/%Y} — {other.end_date:%d/%m/%Y}'
                other_name = LEAVE_TYPES[other.leave_type]['name']
                if other.leave_type == data['leave_type']:
                    refuse(f'Ходимга {other_name.lower()} таътили расмийлаштирилган: {period}.')
                if data['start_date'] <= other.end_date and other.start_date <= data['end_date']:
                    refuse(f'Бу кунлар ходимнинг {other_name.lower()} таътилига тўғри келади: {period}.')
            if employee.date_of_employment and data['start_date'] < employee.date_of_employment:
                raise serializers.ValidationError({'start_date': [
                    f'Ишга қабул қилинган санадан ({employee.date_of_employment:%d/%m/%Y}) олдин бўлиши мумкин эмас.',
                ]})
            vacation = EmployeeVacation.objects.create(
                employee=employee, granted_by_username=request.user.get_username(), **data,
            )
            started = vacation.start_date <= timezone.localdate()
            if started:
                start_vacation(employee, vacation)

        security_log.info('employee vacation granted: employee=%s tabel=%s vacation=%s username=%r ip=%s',
                          employee.pk, employee.tabel_number, vacation.pk, request.user.get_username(), client_ip(request))
        name = LEAVE_TYPES[vacation.leave_type]['name']
        message = (
            f'Ходим {name.lower()} таътилига чиқарилди' if started
            else f'{name} таътили расмийлаштирилди: {vacation.start_date:%d/%m/%Y} дан бошланади'
        )
        return Response({'success': True, 'message': message, 'data': {'slug': employee.slug}})


class EmployeeVacationReturnTemplateView(APIView):
    """POST {leave_type, returned_date} (сукут — бугун): ходим муддатидан олдин ишга қайтди. Бошланмаган таътил эса бекор қилинади."""

    permission_classes = [IsAuthenticated, IsAdminOrHrRole]

    def post(self, request, pk, *args, **kwargs):
        serializer = ReturnSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        returned_date = serializer.validated_data.get('returned_date') or timezone.localdate()
        leave_type = serializer.validated_data['leave_type']
        name = LEAVE_TYPES[leave_type]['name']
        username = request.user.get_username()

        with transaction.atomic():
            employee = lock_employee(pk)
            vacation = open_vacations(employee).filter(leave_type=leave_type).first()
            if vacation is None and employee.status_key != leave_type:
                refuse(f'Ходим {name.lower()} таътилида эмас.')
            if vacation is not None and not vacation.is_started:
                close_vacation(vacation, username=username)
                message = f'{name} таътили бекор қилинди'
            else:
                if vacation is not None:
                    if returned_date < vacation.start_date:
                        raise serializers.ValidationError({'returned_date': [
                            f'Таътил бошланган санадан ({vacation.start_date:%d/%m/%Y}) олдин бўлиши мумкин эмас.',
                        ]})
                    close_vacation(vacation, returned_date=returned_date, username=username)
                back_to_work(employee, vacation)
                message = f'Ходим {name.lower()} таътилидан қайтарилди'

        security_log.info('employee vacation closed: employee=%s tabel=%s vacation=%s username=%r ip=%s',
                          employee.pk, employee.tabel_number, getattr(vacation, 'pk', None), username, client_ip(request))
        return Response({'success': True, 'message': message, 'data': {'slug': employee.slug}})
