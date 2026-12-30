"""«Бошқа ишга ўтказиш» API си (веб-саҳифа учун). Фақат администратор ва HR. Тарих — orders.py."""
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .archive_views import OrderSerializer
from .models import Department, Employee, EmployeeReplacement, EmployeeTransfer, Section
from .permissions import IsAdminOrHrRole
from .security import client_ip, security_log
from .serializers import EmployeeSerializer
from .staff import is_no_staff_section_name, normalize_position, position_latin_names


class TransferSerializer(OrderSerializer):
    """Янги иш жойи ва буйруқ. Лавозим — штат қатори (+ «шогирди»); штатсиз бўлимда («Шогиртлар», «Св.шт.») — матн.

    Штат, бўш иш ўрни ва цех-бўлим мослигини EmployeeSerializer текширади: карточкани сақлашдаги қоидаларнинг ўзи.
    """

    department_id = serializers.PrimaryKeyRelatedField(queryset=Department.objects.all(), error_messages={
        'required': 'Янги цехни танланг.', 'null': 'Янги цехни танланг.',
    })
    section_id = serializers.PrimaryKeyRelatedField(queryset=Section.objects.all(), allow_null=True, default=None)
    staff_position_id = serializers.IntegerField(allow_null=True, default=None)
    position_suffix = serializers.CharField(allow_blank=True, required=False)
    position_suffix_latin = serializers.CharField(allow_blank=True, required=False)
    position = serializers.CharField(allow_blank=True, default='')
    position_latin = serializers.CharField(allow_blank=True, default='')
    grade = serializers.CharField(allow_blank=True, required=False)   # юборилмаса, даража ўзгармайди

    def validate(self, attrs):
        section = attrs['section_id']
        attrs['without_staff'] = section is not None and is_no_staff_section_name(section.name)
        if attrs['without_staff']:
            attrs['position'] = ' '.join(attrs['position'].split())
            if not attrs['position']:
                raise serializers.ValidationError({'position': 'Янги лавозимни киритинг.'})
        elif not attrs['staff_position_id']:
            raise serializers.ValidationError({'staff_position_id': 'Янги лавозимни танланг.'})
        return attrs


def workplace(employee):
    return employee.department_id, employee.section_id, normalize_position(employee.position)


def workplace_names(employee, side):
    """Ходимнинг ҳозирги иш жойи EmployeeTransfer нинг from_* ёки to_* майдонлари кўринишида."""
    department, section = employee.department, employee.section
    return {
        f'{side}_department_name': department.name if department else '',
        f'{side}_department_name_latin': department.name_latin if department else '',
        f'{side}_section_name': section.name if section else '',
        f'{side}_section_name_latin': section.name_latin if section else '',
        f'{side}_position': ' '.join((employee.position or '').split()),
        f'{side}_position_latin': ' '.join((employee.position_latin or '').split()),
        f'{side}_grade': employee.grade or '',
    }


def new_workplace_data(employee, data):
    """Текширилган сўров → EmployeeSerializer учун майдонлар."""
    section = data['section_id']
    fields = {'department_id': data['department_id'].pk, 'section_id': section.pk if section else None}
    if 'grade' in data:
        fields['grade'] = data['grade']
    if not data['without_staff']:
        names = ('staff_position_id', 'position_suffix', 'position_suffix_latin')
        return fields | {name: data[name] for name in names if name in data}
    key = normalize_position(data['position'])
    # Лотинчаси ёзилмаган бўлса: номи ўзгармаса — ходимники, акс ҳолда шу номли ходимлардагиси (эскиси ёпишиб қолмасин).
    latin = data['position_latin'] or (employee.position_latin if normalize_position(employee.position) == key else '')
    return fields | {'position': data['position'], 'position_latin': latin or position_latin_names().get(key, '')}


class EmployeeTransferTemplateView(APIView):
    """POST {department_id, section_id, staff_position_id | position, grade, order_number, order_date}: ходим дарҳол ўтади.

    Ҳозирги иш жойининг ўзи юборилса, фақат даража (разряд) ўзгаради.
    """

    permission_classes = [IsAuthenticated, IsAdminOrHrRole]

    def post(self, request, pk, *args, **kwargs):
        serializer = TransferSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            employee = get_object_or_404(
                Employee.objects.select_for_update(of=('self',)).select_related('department', 'section', 'user__profile')
                .filter(is_deleted=False),
                pk=pk,
            )
            if employee.date_of_employment and data['order_date'] < employee.date_of_employment:
                raise serializers.ValidationError({'order_date': [
                    f'Ишга қабул қилинган санадан ({employee.date_of_employment:%d/%m/%Y}) олдин бўлиши мумкин эмас.',
                ]})
            before, old_grade, old_names = workplace(employee), employee.grade or '', workplace_names(employee, 'from')
            writer = EmployeeSerializer(employee, data=new_workplace_data(employee, data), partial=True, context={'request': request})
            writer.is_valid(raise_exception=True)
            extra = {'staff_position': None} if data['without_staff'] else {}
            employee = writer.save(**extra)
            moved = workplace(employee) != before
            if moved:
                employee.date_of_change_position = data['order_date']
                employee.save(update_fields=['date_of_change_position'])
            elif (employee.grade or '') == old_grade:
                raise serializers.ValidationError({
                    'detail': 'Ходим ҳозир ҳам шу цех, бўлим ва лавозимда ишлайди: бошқасини танланг ёки даражасини ўзгартиринг.',
                })
            if employee.department_id != before[0]:
                # Ўринбосар ходим билан бир цехдан бўлади (replacements.py): бошқа цехга ўтганда у тайинловлар тугайди.
                EmployeeReplacement.objects.filter(Q(employee=employee) | Q(substitute=employee)).delete()
            transfer = EmployeeTransfer.objects.create(
                employee=employee, order_number=data['order_number'], order_date=data['order_date'],
                transferred_by_username=request.user.get_username(), **old_names, **workplace_names(employee, 'to'),
            )

        security_log.info('employee transferred: employee=%s tabel=%s transfer=%s username=%r ip=%s',
                          employee.pk, employee.tabel_number, transfer.pk, request.user.get_username(), client_ip(request))
        message = 'Ходим бошқа ишга ўтказилди' if moved else 'Ходимнинг даражаси ўзгартирилди'
        return Response({'success': True, 'message': message, 'data': {'slug': employee.slug}})
