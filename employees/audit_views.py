"""«Амаллар тарихи» API си (веб-саҳифа учун). Фақат администратор, фақат ўқиш: ёзувни ўзгартириб ёки ўчириб бўлмайди."""
from datetime import datetime, time, timedelta

from django.db import models
from django.utils import timezone
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from .models import AUDIT_ACTION_CHOICES, AUDIT_OBJECT_CHOICES, AUDIT_ROLE_CHOICES, AuditLog, Employee, ROLE_ADMIN, ROLE_HR
from .permissions import IsAdminRole
from .serializers import EMPLOYEE_DATE_INPUT_FORMATS
from .template_views import StandardResultsSetPagination

STAFF_ROLES = 'staff'   # «Администратор ва HR» — тизим билан ишлайдиганлар


class AuditParamsSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=[STAFF_ROLES, *dict(AUDIT_ROLE_CHOICES)], required=False)
    action = serializers.ChoiceField(choices=AUDIT_ACTION_CHOICES, required=False)
    object_type = serializers.ChoiceField(choices=AUDIT_OBJECT_CHOICES, required=False)
    username = serializers.CharField(required=False)
    search = serializers.CharField(required=False)
    date_from = serializers.DateField(input_formats=EMPLOYEE_DATE_INPUT_FORMATS, required=False)
    date_to = serializers.DateField(input_formats=EMPLOYEE_DATE_INPUT_FORMATS, required=False)


def day_start(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def audit_queryset(params):
    """params — текширилган филтрлар. Давр иккала кунни ҳам ўз ичига олади."""
    queryset = AuditLog.objects.all()
    role = params.get('role')
    if role:
        queryset = queryset.filter(role__in=[ROLE_ADMIN, ROLE_HR] if role == STAFF_ROLES else [role])
    for name in ('action', 'object_type', 'username'):
        if params.get(name):
            queryset = queryset.filter(**{name: params[name]})
    for word in params.get('search', '').split():
        queryset = queryset.filter(
            models.Q(object_name__icontains=word) | models.Q(username__icontains=word)
            | models.Q(user_name__icontains=word) | models.Q(note__icontains=word)
        )
    if params.get('date_from'):
        queryset = queryset.filter(created_at__gte=day_start(params['date_from']))
    if params.get('date_to'):
        queryset = queryset.filter(created_at__lt=day_start(params['date_to'] + timedelta(days=1)))
    return queryset


def audit_users():
    """Филтрдаги рўйхат: тарихда амали бор администратор ва HR лар."""
    return (
        AuditLog.objects.filter(role__in=[ROLE_ADMIN, ROLE_HR]).exclude(username='')
        .order_by('username').values('username').annotate(name=models.Max('user_name'))
    )


class AuditLogSerializer(serializers.ModelSerializer):
    created_at = serializers.DateTimeField(format='%d/%m/%Y %H:%M:%S')
    role_label = serializers.CharField(source='get_role_display')
    action_label = serializers.CharField(source='get_action_display')
    object_label = serializers.CharField(source='get_object_type_display')
    url = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            'id', 'created_at', 'username', 'user_name', 'role_label', 'ip', 'action', 'action_label',
            'object_label', 'object_name', 'url', 'changes', 'note',
        ]

    def get_url(self, entry):
        return self.context['employee_urls'].get(entry.object_id, '') if entry.object_type == 'employee' else ''


def employee_urls(entries):
    """Саҳифадаги ходимлар карточкаси (битта сўровда). Ўчирилган ходимга ҳавола йўқ."""
    ids = {entry.object_id for entry in entries if entry.object_type == 'employee'}
    rows = Employee.objects.filter(pk__in=ids).filter(
        models.Q(is_deleted=False) | models.Q(archive_record__isnull=False),
    ).values_list('pk', 'slug', 'is_deleted')
    return {pk: f'/{"archive" if is_deleted else "employees"}/{slug}/' for pk, slug, is_deleted in rows}


class AuditLogTemplateView(generics.ListAPIView):
    """GET ?page, page_size, search, role (staff — администратор ва HR), username, action, object_type, date_from, date_to."""

    serializer_class = AuditLogSerializer
    permission_classes = [IsAuthenticated, IsAdminRole]
    pagination_class = StandardResultsSetPagination

    def get_queryset(self):
        # Бўш қийматлар («?role=») танланмаган филтр ҳисобланади.
        params = AuditParamsSerializer(data={key: value for key, value in self.request.query_params.items() if value.strip()})
        params.is_valid(raise_exception=True)
        return audit_queryset(params.validated_data)

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.get_queryset())
        context = {**self.get_serializer_context(), 'employee_urls': employee_urls(page)}
        return self.get_paginated_response(AuditLogSerializer(page, many=True, context=context).data)
