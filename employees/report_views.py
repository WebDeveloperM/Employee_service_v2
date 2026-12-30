"""«Ҳисобот» API си (веб-саҳифа учун): ишдан бўшатилган ва ишлаётган ходимлар, давр бўйича. Фақат администратор ва HR."""
from django.db import models
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from .latin import employee_latin_full_name
from .models import Employee
from .permissions import IsAdminOrHrRole
from .serializers import EMPLOYEE_DATE_INPUT_FORMATS, EMPLOYEE_DATE_OUTPUT_FORMAT
from .template_views import StandardResultsSetPagination, filter_employees
from .thumbnails import thumbnail_url

IN_LIST = models.Q(is_deleted=False)
# TB ўчирган (архив ёзуви йўқ) ходимлар ҳисоботга кирмайди: уларнинг шартномаси бу ерда бекор қилинмаган.
DISMISSED = models.Q(is_deleted=True, archive_record__isnull=False)
REPORT_STATUSES = {
    'dismissed': DISMISSED,
    'active': IN_LIST & models.Q(is_active=True),
    'inactive': IN_LIST & models.Q(is_active=False),
    'all': IN_LIST | DISMISSED,
}


class ReportParamsSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=list(REPORT_STATUSES), default='dismissed')
    date_from = serializers.DateField(input_formats=EMPLOYEE_DATE_INPUT_FORMATS, required=False)
    date_to = serializers.DateField(input_formats=EMPLOYEE_DATE_INPUT_FORMATS, required=False)


def in_period(field, date_from, date_to):
    condition = models.Q()
    if date_from:
        condition &= models.Q(**{f'{field}__gte': date_from})
    if date_to:
        condition &= models.Q(**{f'{field}__lte': date_to})
    return condition


class EmployeeReportSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source='__str__')
    full_name_latin = serializers.SerializerMethodField()
    photo = serializers.SerializerMethodField()
    date_of_employment = serializers.DateField(format=EMPLOYEE_DATE_OUTPUT_FORMAT)

    class Meta:
        model = Employee
        fields = ['id', 'slug', 'full_name', 'full_name_latin', 'tabel_number', 'position', 'position_latin', 'photo', 'date_of_employment']

    def get_full_name_latin(self, employee):
        return employee_latin_full_name(employee)

    def get_photo(self, employee):
        return thumbnail_url(employee.base_image, self.context.get('request')) or ''

    def to_representation(self, employee):
        data = super().to_representation(employee)
        record = employee.archive_record if employee.is_deleted else None
        for unit in ('department', 'section'):
            # Бўшатилган ходимнинг цехи ва бўлими — ишдан бўшаган пайтдагиси (улар кейин ўчирилган бўлиши мумкин).
            source, prefix = (record, f'{unit}_') if record else (getattr(employee, unit), '')
            data[f'{unit}_name'] = getattr(source, f'{prefix}name', '')
            data[f'{unit}_name_latin'] = getattr(source, f'{prefix}name_latin', '')
        data.update({
            'is_dismissed': record is not None,
            'dismissal_date': record.dismissal_date.strftime(EMPLOYEE_DATE_OUTPUT_FORMAT) if record else '',
            'order_number': record.order_number if record else '',
            'order_date': record.order_date.strftime(EMPLOYEE_DATE_OUTPUT_FORMAT) if record else '',
        })
        return data


class EmployeeReportTemplateView(generics.ListAPIView):
    """Ҳисобот: рўйхатдаги филтрлар (filter_employees) + status + date_from/date_to (кк/оо/йййй, иккала кун ҳам киради).

    status: dismissed (сукут), active, inactive, all. Давр dismissed да ишдан бўшатилган, active/inactive да ишга қабул
    қилинган сана бўйича; all да — шу даврда қабул қилинган ёки бўшатилганлар. Охирги бўшаганлар биринчи, кейин охирги
    қабул қилинганлар.
    """

    serializer_class = EmployeeReportSerializer
    permission_classes = [IsAuthenticated, IsAdminOrHrRole]
    pagination_class = StandardResultsSetPagination

    def get_queryset(self):
        # Бўш қийматлар («?date_from=») танланмаган филтр ҳисобланади.
        params = ReportParamsSerializer(data={key: value for key, value in self.request.query_params.items() if value.strip()})
        params.is_valid(raise_exception=True)
        status = params.validated_data['status']
        period = (params.validated_data.get('date_from'), params.validated_data.get('date_to'))

        queryset = Employee.objects.select_related('department', 'section', 'archive_record').filter(REPORT_STATUSES[status])
        if any(period):
            condition = models.Q(pk__in=[])
            if status != 'dismissed':
                condition |= in_period('date_of_employment', *period)
            if status in ('dismissed', 'all'):
                condition |= in_period('archive_record__dismissal_date', *period)
            queryset = queryset.filter(condition)

        return filter_employees(
            queryset, self.request.query_params,
            extra_search_fields=('archive_record__department_name', 'archive_record__section_name', 'archive_record__order_number'),
            extra_latin_search_fields=('archive_record__department_name_latin', 'archive_record__section_name_latin'),
        ).order_by(
            models.F('archive_record__dismissal_date').desc(nulls_last=True),
            models.F('date_of_employment').desc(nulls_last=True),
            'last_name', 'first_name', 'surname', 'id',
        )
