"""«Архив» API си (веб-саҳифа учун): шартномани бекор қилиш ва архивдаги ходимлар рўйхати. Фақат администратор ва HR."""
from django.db import models, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .archive import archive_employee
from .latin import employee_latin_full_name, old_latin_to_new
from .models import Employee, EmployeeArchive
from .permissions import IsAdminOrHrRole, is_admin
from .security import client_ip, security_log
from .serializers import EMPLOYEE_DATE_INPUT_FORMATS, EMPLOYEE_DATE_OUTPUT_FORMAT, is_privileged_account
from .template_views import StandardResultsSetPagination
from .thumbnails import thumbnail_url

OLDEST_YEAR = 1950   # «0026» каби чала ёзилган йилни қабул қилмаслик учун


class PastDateField(serializers.DateField):
    """Бугунги ёки ўтган сана: ходим архивга дарҳол ўтади, шунинг учун келажакдаги сана қабул қилинмайди."""

    default_error_messages = {
        'required': 'Санани киритинг.',
        'null': 'Санани киритинг.',
        'invalid': 'Санани кк/оо/йййй кўринишида киритинг.',
        'future': 'Сана келажакда бўлиши мумкин эмас.',
        'too_old': 'Йил нотўғри киритилган.',
    }

    def __init__(self, **kwargs):
        super().__init__(input_formats=EMPLOYEE_DATE_INPUT_FORMATS, format=EMPLOYEE_DATE_OUTPUT_FORMAT, **kwargs)

    def to_internal_value(self, value):
        value = super().to_internal_value(value)
        if value > timezone.localdate():
            self.fail('future')
        if value.year < OLDEST_YEAR:
            self.fail('too_old')
        return value


class DismissalSerializer(serializers.Serializer):
    dismissal_date = PastDateField()
    order_number = serializers.CharField(max_length=50, error_messages={
        'required': 'Буйруқ рақамини киритинг.', 'blank': 'Буйруқ рақамини киритинг.', 'null': 'Буйруқ рақамини киритинг.',
        'max_length': 'Буйруқ рақами 50 та белгидан ошмаслиги керак.',
    })
    order_date = PastDateField()


class EmployeeDismissTemplateView(APIView):
    """POST {dismissal_date, order_number, order_date}: меҳнат шартномаси бекор қилинади, ходим архивга ўтади."""

    permission_classes = [IsAuthenticated, IsAdminOrHrRole]

    def post(self, request, pk, *args, **kwargs):
        serializer = DismissalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            employee = get_object_or_404(
                Employee.objects.select_for_update(of=('self',)).select_related('department', 'section', 'user__profile')
                .filter(is_deleted=False),
                pk=pk,
            )
            if employee.user_id and employee.user_id == request.user.pk:
                raise PermissionDenied('Ўзингизнинг меҳнат шартномангизни бекор қила олмайсиз.')
            # Ходимнинг ҳисоби ҳам ёпилади: HR бу йўл билан администратор ёки бошқа HR ни чиқариб юбора олмасин.
            if is_privileged_account(employee.user) and not is_admin(request.user):
                raise PermissionDenied('Администратор ёки HR менежер ходимининг шартномасини фақат администратор бекор қила олади.')
            if employee.date_of_employment and data['dismissal_date'] < employee.date_of_employment:
                raise serializers.ValidationError({'dismissal_date': [
                    f'Ишга қабул қилинган санадан ({employee.date_of_employment:%d/%m/%Y}) олдин бўлиши мумкин эмас.',
                ]})
            record = archive_employee(employee, archived_by_username=request.user.get_username(), **data)

        security_log.info('employee archived: employee=%s tabel=%s username=%r ip=%s',
                          employee.pk, employee.tabel_number, request.user.get_username(), client_ip(request))
        return Response({
            'success': True,
            'message': 'Меҳнат шартномаси бекор қилинди, ходим архивга ўтказилди',
            'data': EmployeeArchiveSerializer(record, context={'request': request}).data,
        })


class EmployeeArchiveSerializer(serializers.ModelSerializer):
    slug = serializers.CharField(source='employee.slug')
    full_name = serializers.CharField(source='employee.__str__')
    full_name_latin = serializers.SerializerMethodField()
    tabel_number = serializers.CharField(source='employee.tabel_number')
    position = serializers.CharField(source='employee.position')
    position_latin = serializers.CharField(source='employee.position_latin')
    photo = serializers.SerializerMethodField()
    dismissal_date = serializers.DateField(format=EMPLOYEE_DATE_OUTPUT_FORMAT)
    order_date = serializers.DateField(format=EMPLOYEE_DATE_OUTPUT_FORMAT)

    class Meta:
        model = EmployeeArchive
        fields = [
            'id', 'slug', 'full_name', 'full_name_latin', 'tabel_number', 'position', 'position_latin', 'photo',
            'department_name', 'department_name_latin', 'section_name', 'section_name_latin',
            'dismissal_date', 'order_number', 'order_date',
        ]

    def get_full_name_latin(self, record):
        return employee_latin_full_name(record.employee)

    def get_photo(self, record):
        return thumbnail_url(record.employee.base_image, self.context.get('request')) or ''


class EmployeeArchiveListTemplateView(generics.ListAPIView):
    """Архивдаги ходимлар, охирги бўшаганлар биринчи. ?search= — ҳар бир сўз Ф.И.Ш., табель, лавозим, цех ёки буйруқ рақамида."""

    serializer_class = EmployeeArchiveSerializer
    permission_classes = [IsAuthenticated, IsAdminOrHrRole]
    pagination_class = StandardResultsSetPagination

    CYRILLIC_FIELDS = (
        'employee__last_name', 'employee__first_name', 'employee__surname', 'employee__tabel_number', 'employee__position',
        'department_name', 'section_name', 'order_number',
    )
    LATIN_FIELDS = (
        'employee__last_name_latin', 'employee__first_name_latin', 'employee__surname_latin', 'employee__position_latin',
        'department_name_latin', 'section_name_latin',
    )

    def get_queryset(self):
        queryset = EmployeeArchive.objects.select_related('employee').filter(employee__is_deleted=True)
        for word in self.request.query_params.get('search', '').split():
            condition = models.Q()
            for field in self.CYRILLIC_FIELDS:
                condition |= models.Q(**{f'{field}__icontains': word})
            for field in self.LATIN_FIELDS:
                condition |= models.Q(**{f'{field}__icontains': old_latin_to_new(word)})
            queryset = queryset.filter(condition)
        return queryset
