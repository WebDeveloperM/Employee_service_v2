import os
import re
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from django.contrib.auth.models import User
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.validators import UniqueValidator

from .models import Department, Employee, EmployeeCategory, PositionCategory, Section, StaffPosition, UserProfile, WorkSchedule, GRADE_RE, STATUS_WORKING, ROLE_ADMIN, ROLE_CHOICES, ROLE_HR, ROLE_USER, WORK_STATUS_CHOICES
from .archive import is_archived
from .latin import clean_latin_value, employee_latin_full_name
from .permissions import is_admin, is_service_api_request
from .replacements import ReplacementError, clear_replacement, resolve_substitute, set_replacement
from .sections_tree import MAX_SECTION_DEPTH, SectionIndex
from .staff import (
    apprentice_position, collect_staff_stats, current_staff_position_id, employee_rate, is_no_staff_section_name, normalize_position, plain_number,
    position_latin_names, staff_position_latin, staff_vacancy_problem, vacant_places,
)
from .thumbnails import thumbnail_url

from django.contrib.auth.models import User as AuthUser


EMPLOYEE_DATE_INPUT_FORMATS = ['%d.%m.%Y', '%d/%m/%Y', '%Y-%m-%d']
PASSWORD_MIN_LENGTH = 8
PRIVILEGED_ROLES = {ROLE_ADMIN, ROLE_HR}


def password_problems(password):
    """Паролдаги камчиликлар (ўзбекча). Бўш рўйхат — парол етарли даражада мураккаб."""
    from django.contrib.auth.password_validation import CommonPasswordValidator
    from django.core.exceptions import ValidationError as DjangoValidationError

    problems = []
    if len(password) < PASSWORD_MIN_LENGTH:
        problems.append(f'Парол камида {PASSWORD_MIN_LENGTH} та белгидан иборат бўлиши керак')
    if not any(char.isdigit() for char in password):
        problems.append('Парол камида битта рақамни ўз ичига олиши керак')
    if not any(char.isalpha() for char in password):
        problems.append('Парол камида битта ҳарфни ўз ичига олиши керак')
    try:
        CommonPasswordValidator().validate(password)
    except DjangoValidationError:
        problems.append('Бу парол жуда кенг тарқалган, бошқасини танланг')
    return problems


def login_problem(value):
    """Логин фақат ҳарф, рақам ва @ . + - _ дан иборат бўлсин (Django фойдаланувчи номи қоидаси).

    Олдин ихтиёрий белги мумкин эди: қўштирноқ ёки «<» бор логин саҳифада HTML/JS бўлиб ишлаши мумкин эди.
    """
    from django.contrib.auth.validators import UnicodeUsernameValidator
    from django.core.exceptions import ValidationError as DjangoValidationError

    try:
        UnicodeUsernameValidator()(value)
    except DjangoValidationError:
        return 'Логин фақат ҳарф, рақам ва @ . + - _ белгиларидан иборат бўлиши керак (бўшлиқсиз).'
    return ''


def request_user(serializer):
    request = serializer.context.get('request')
    return getattr(request, 'user', None)


def is_trusted_writer(serializer):
    """Администратор ёки бошқа тизим сервис калити билан (TB / ppe_product ходимнинг ҳолатини ўзи синхронлайди)."""
    request = serializer.context.get('request')
    return is_admin(getattr(request, 'user', None)) or (request is not None and is_service_api_request(request))


def is_privileged_account(user):
    """Администратор, HR ёки суперфойдаланувчи ҳисоби: уни фақат администратор бошқаради."""
    if user is None:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    return profile is not None and profile.role in PRIVILEGED_ROLES


def create_login_user(*, username, password, first_name='', last_name='', email='', is_active=True):
    """Логин учун фойдаланувчи. Пароль берилмаса — киришга яроқсиз пароль (олдин «changeme123» эди:
    барча шундай ҳисобларга бир хил маълум парол билан кириш мумкин эди). Паролни кейин администратор/HR беради."""
    user = User(username=username, first_name=first_name, last_name=last_name, email=email, is_active=is_active)
    if password:
        user.set_password(password)
    else:
        user.set_unusable_password()
    user.save()
    return user
EMPLOYEE_DATE_OUTPUT_FORMAT = '%d/%m/%Y'


def normalize_uploaded_filename(file_name, max_stem_length=40):
    original_name = os.path.basename(file_name or '')
    stem, extension = os.path.splitext(original_name)
    safe_extension = extension[:10]
    safe_stem = ''.join(ch if ch.isalnum() or ch in {'-', '_'} else '-' for ch in stem).strip('-_') or 'upload'
    safe_stem = safe_stem[:max_stem_length]
    return f'{safe_stem}-{uuid4().hex[:8]}{safe_extension}'


class BlankableDateField(serializers.DateField):
    def to_internal_value(self, value):
        if value in ('', None):
            return None
        return super().to_internal_value(value)


class SanitizedImageField(serializers.ImageField):
    def to_internal_value(self, data):
        if hasattr(data, 'name') and data.name:
            data.name = normalize_uploaded_filename(data.name)
        return super().to_internal_value(data)


class UserProfileSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username')
    first_name = serializers.CharField(source='user.first_name', allow_blank=True, required=False)
    last_name = serializers.CharField(source='user.last_name', allow_blank=True, required=False)
    email = serializers.EmailField(source='user.email', allow_blank=True, required=False)
    is_active = serializers.BooleanField(source='user.is_active', required=False)
    role_display = serializers.CharField(source='get_role_display', read_only=True)
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    user_id = serializers.IntegerField(source='user.id', read_only=True)
    has_face_image = serializers.SerializerMethodField()
    face_image_url = serializers.SerializerMethodField()

    class Meta:
        model = UserProfile
        fields = [
            'id',
            'user_id',
            'username',
            'first_name',
            'last_name',
            'email',
            'role',
            'role_display',
            'is_active',
            'password',
            'face_image_url',
            'has_face_image',
            'face_id_login_enabled',
        ]

    def validate_face_id_login_enabled(self, value):
        # «Face ID орқали кириш»ни фақат администратор ўзгартиради: HR ёки ходимнинг ўзи (профил саҳифасидан) ўчира олмайди.
        current = self.instance.face_id_login_enabled if self.instance is not None else True
        if value != current:
            request = self.context.get('request')
            requester = getattr(getattr(request, 'user', None), 'profile', None)
            if requester is None or requester.role != ROLE_ADMIN:
                raise PermissionDenied('«Face ID орқали кириш»ни фақат администратор ўзгартира олади.')
        return value

    def validate_username(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Логинни киритиш мажбурий")
        current = self.instance.user.username if self.instance is not None else None
        if value.strip() != current:
            problem = login_problem(value.strip())
            if problem:
                raise serializers.ValidationError(problem)
        queryset = User.objects.filter(username=value.strip())
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.user_id)
        if queryset.exists():
            raise serializers.ValidationError("Бундай логинли фойдаланувчи аллақачон мавжуд")
        return value.strip()

    def validate_password(self, value):
        if not self.instance and (not value or not value.strip()):
            raise serializers.ValidationError("Янги фойдаланувчи учун парол мажбурий")

        if value:
            problems = password_problems(value)
            if problems:
                raise serializers.ValidationError(problems)

        return value

    def validate_role(self, value):
        # Ролни фақат администратор беради ва ўзгартиради: олдин оддий ходим ўз профилида ўзини
        # «Администратор» қила олар эди, HR эса ўзини ёки бошқаларни администратор қилар эди.
        current = self.instance.role if self.instance is not None else ROLE_USER
        if value != current and not is_admin(request_user(self)):
            raise PermissionDenied('Ролни фақат администратор ўзгартира олади.')
        return value

    def _validate_unique_profile_field(self, field_name, value):
        normalized = (value or '').strip()
        if not normalized:
            return ''

        queryset = UserProfile.objects.filter(**{field_name: normalized})
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError({field_name: 'Бу қиймат аллақачон бошқа фойдаланувчига боғланган.'})
        return normalized

    def validate(self, attrs):
        requester = request_user(self)
        if self.instance is not None and not is_admin(requester):
            target = self.instance.user
            is_self = requester is not None and target.pk == requester.pk
            if is_privileged_account(target) and not is_self:
                raise PermissionDenied('Администратор ва HR менежер ҳисобларини фақат администратор ўзгартира олади.')
            user_data = attrs.get('user', {})
            if is_self and 'is_active' in user_data and user_data['is_active'] != target.is_active:
                raise PermissionDenied('Ўз ҳисобингизни ўчириб-ёқиш мумкин эмас.')

        role = attrs.get('role', getattr(self.instance, 'role', ROLE_USER))
        has_existing_face = bool(getattr(self.instance, 'avatar_image', None))
        face_id_login_enabled = attrs.get('face_id_login_enabled', getattr(self.instance, 'face_id_login_enabled', True))

        # Асосий тасвир Face ID учун керак: Face ID орқали кириш ўчирилган бўлса, тасвирсиз ҳам рол берилади.
        if role in {'admin', 'hr'} and face_id_login_enabled and not has_existing_face:
            raise serializers.ValidationError({'role': 'Администратор ва HR менежер роллари учун ходим карточкасида асосий тасвирни юклаш керак.'})

        return attrs

    def _clone_uploaded_image(self, uploaded_file, fallback_name):
        if uploaded_file in (None, serializers.empty):
            return None

        file_name = os.path.basename(getattr(uploaded_file, 'name', '') or fallback_name)
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        content = uploaded_file.read()
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        return ContentFile(content, name=file_name)

    def _sync_profile_face_image(self, profile, uploaded_file):
        if profile is None:
            return
        if uploaded_file is None:
            profile.face_image = None
            profile.save(update_fields=['face_image'])
            return

        profile.face_image = self._clone_uploaded_image(uploaded_file, 'profile-face.jpg')
        profile.save(update_fields=['face_image'])

    def create(self, validated_data):
        user_data = validated_data.pop('user', {})
        password = validated_data.pop('password', '')
        role = validated_data.get('role', ROLE_USER)

        user = create_login_user(
            username=user_data.get('username', ''),
            first_name=user_data.get('first_name', ''),
            last_name=user_data.get('last_name', ''),
            email=user_data.get('email', ''),
            password=password,
            is_active=user_data.get('is_active', True),
        )
        return UserProfile.objects.create(user=user, role=role, face_id_login_enabled=validated_data.get('face_id_login_enabled', True))

    def update(self, instance, validated_data):
        user_data = validated_data.pop('user', {})
        password = validated_data.pop('password', '')
        next_role = validated_data.get('role', instance.role)
        employee = getattr(instance.user, 'employee', None)

        user = instance.user
        if 'username' in user_data:
            user.username = user_data['username']
        if 'first_name' in user_data:
            user.first_name = user_data['first_name']
        if 'last_name' in user_data:
            user.last_name = user_data['last_name']
        if 'email' in user_data:
            user.email = user_data['email']
        if 'is_active' in user_data:
            user.is_active = user_data['is_active']
        if password:
            user.set_password(password)
        user.save()

        if employee is not None:
            update_fields = []
            if employee.login != user.username:
                employee.login = user.username
                update_fields.append('login')
            if employee.is_active != user.is_active:
                employee.is_active = user.is_active
                update_fields.append('is_active')
            if password and employee.password_hash != user.password:
                employee.password_hash = user.password
                update_fields.append('password_hash')
            if update_fields:
                employee.save(update_fields=update_fields)

        instance.role = next_role
        if 'face_id_login_enabled' in validated_data:
            instance.face_id_login_enabled = validated_data['face_id_login_enabled']
        instance.save()
        return instance

    def get_has_face_image(self, obj):
        return bool(obj.avatar_image)

    def get_face_image_url(self, obj):
        avatar_image = obj.avatar_image
        if not avatar_image:
            return None

        request = self.context.get('request')
        if request is None:
            return avatar_image.url
        return request.build_absolute_uri(avatar_image.url)


def latin_value(value):
    """*_latin майдонлари: эски лотин ёзуви (oʻ, gʻ, sh, ch) янги алифбога ўтади, кирилл ҳарфли қиймат қабул қилинмайди."""
    try:
        return clean_latin_value(value)
    except ValueError as exc:
        raise serializers.ValidationError(str(exc)) from exc


class DepartmentSerializer(serializers.ModelSerializer):
    # «Цех ID си» в форме — это sort_order: по нему упорядочены цеха. 0 (по умолчанию) — выбрать автоматически
    # (см. Department.save: число из названия «20-Цех» или следующий свободный номер).
    sort_order = serializers.IntegerField(
        required=False,
        min_value=0,
        max_value=2147483647,
        error_messages={
            'invalid': 'ID бутун сон бўлиши керак.',
            'min_value': 'ID манфий бўлмаслиги керак.',
            'max_value': 'ID жуда катта.',
        },
    )

    class Meta:
        model = Department
        fields = ['id', 'name', 'boss_full_name', 'sort_order', 'name_latin', 'boss_full_name_latin']

    def validate_name_latin(self, value):
        return latin_value(value)

    def validate_boss_full_name_latin(self, value):
        return latin_value(value)


class CategorySerializer(serializers.ModelSerializer):
    """Оддий «номи» рўйхатлари (лавозим тоифаси, ходимлар тоифаси, иш тартиби) учун умумий асос: номи такрорланмайди."""
    duplicate_message = 'Бундай тоифа аллақачон мавжуд.'

    def get_extra_kwargs(self):
        # Моделдаги unique=True DRF UniqueValidator қўшади: у инглизча хабар беради ва фақат айни ҳарфли такрорни тутади.
        # Такрорни validate_name ўзи (катта-кичик ҳарфсиз, ўзбекча хабар билан) текширади.
        extra_kwargs = super().get_extra_kwargs()
        extra_kwargs.setdefault('name', {})['validators'] = []
        return extra_kwargs

    def validate_name_latin(self, value):
        return latin_value(value)

    def validate_name(self, value):
        name = ' '.join(value.split())   # ортиқча бўшлиқлар битта бўшлиққа айланади
        # Катта-кичик ҳарфни Python томонда солиштирамиз: тоифалар кам, ҳар қандай базада кирилл ҳарфлар ҳам тўғри ишлайди.
        if any(existing.casefold() == name.casefold() for existing in self.Meta.model.objects.values_list('name', flat=True)):
            raise serializers.ValidationError(self.duplicate_message)
        return name


class PositionCategorySerializer(CategorySerializer):
    class Meta:
        model = PositionCategory
        fields = ['id', 'name', 'name_latin']


class EmployeeCategorySerializer(CategorySerializer):
    class Meta:
        model = EmployeeCategory
        fields = ['id', 'name', 'name_latin']


class WorkScheduleSerializer(CategorySerializer):
    duplicate_message = 'Бундай иш тартиби аллақачон мавжуд.'

    class Meta:
        model = WorkSchedule
        fields = ['id', 'name', 'name_latin']


class SectionSerializer(serializers.ModelSerializer):
    department = DepartmentSerializer(read_only=True)
    department_id = serializers.PrimaryKeyRelatedField(
        queryset=Department.objects.all(),
        source='department',
        write_only=True,
        required=False,
        allow_null=True,
    )
    # Родительский отдел (NULL — верхний уровень). Читается и пишется как parent_id.
    parent_id = serializers.PrimaryKeyRelatedField(
        queryset=Section.objects.all(), source='parent', required=False, allow_null=True,
    )
    path = serializers.SerializerMethodField()
    # Лотин тилида кўринадиган йўл: ҳар бир бўлимнинг name_latin и, киритилмаган бўлса name (API_LATIN.md).
    path_latin = serializers.SerializerMethodField()
    depth = serializers.SerializerMethodField()
    children_count = serializers.SerializerMethodField()

    class Meta:
        model = Section
        fields = ['id', 'code', 'name', 'name_latin', 'department', 'department_id', 'parent_id', 'path', 'path_latin', 'depth', 'children_count']
        # Пустой список вместо автоматического: DRF 3.15 разворачивает двухполевое ограничение
        # (department, code) и делает code обязательным со значением по умолчанию '' — тогда PUT
        # без code затирал бы ID, а создание без ID не проходило бы. Правило «название уникально
        # в цехе» (unique_together) сохранено, но проверяется в validate(): стандартный
        # UniqueTogetherValidator отвечал по-английски («The fields department_id, name must make
        # a unique set.») и не говорил, какой именно отдел занимает это название.
        validators = []

    def _index(self):
        # Список передаёт готовый индекс в context; для одиночных ответов строим один раз.
        index = self.context.get('section_index')
        if index is None:
            index = self.context['section_index'] = SectionIndex()
        return index

    def save(self, **kwargs):
        instance = super().save(**kwargs)
        self.context.pop('section_index', None)   # индекс устарел: путь и глубина могли измениться
        return instance

    def get_path(self, obj):
        return self._index().path(obj.pk)

    def get_path_latin(self, obj) -> str:
        return self._index().path(obj.pk, latin=True)

    def get_depth(self, obj):
        return self._index().depth(obj.pk)

    def get_children_count(self, obj):
        return self._index().children_count(obj.pk)

    def validate_code(self, value):
        return (value or '').strip()

    def validate_name_latin(self, value):
        return latin_value(value)

    def _duplicate_name_message(self, existing, parent, *, creating):
        where = 'асосий бўлим' if existing.parent_id is None else self._index().path(existing.pk)
        message = f'Бу цехда «{existing.name}» номли бўлим аллақачон мавжуд ({where}). Бўлим номи цех бўйича ноёб бўлиши керак.'
        # Типик ҳолат: мавжуд асосий бўлимни ички бўлим қилмоқчи — янги нусха яратиш эмас, мавжудини кўчириш керак.
        if creating and parent is not None and existing.parent_id is None:
            message += f' Уни «{parent.name}» ичига кўчириш учун янгисини яратманг: мавжуд бўлимни таҳрирлаб, «Юқори бўлим»ни танланг.'
        return message

    def validate(self, attrs):
        # При правке цех, ID или родитель могут не прийти — берём их из самого отдела.
        instance = self.instance
        code = attrs.get('code', instance.code if instance is not None else '')
        department = attrs.get('department', instance.department if instance is not None else None)
        parent = attrs['parent'] if 'parent' in attrs else (instance.parent if instance is not None else None)

        # Новый отдел всегда создаётся в каком-то цеху (раньше это требовал UniqueTogetherValidator).
        if instance is None and department is None:
            raise serializers.ValidationError({'department_id': 'Цехни танланг.'})

        # Название уникально внутри цеха (и для вложенных отделов тоже: на это опирается импорт из Excel).
        name = attrs.get('name', instance.name if instance is not None else None)
        if name is not None and department is not None:
            same_name = Section.objects.filter(department=department, name=name)
            if instance is not None:
                same_name = same_name.exclude(pk=instance.pk)
            existing = same_name.first()
            if existing is not None:
                raise serializers.ValidationError({'name': self._duplicate_name_message(existing, parent, creating=instance is None)})

        # «ID отдела» уникален среди «соседей»: отделы верхнего уровня нумеруются внутри цеха,
        # вложенные — внутри своего родителя (у каждого родителя своя нумерация 1, 2, 3 …).
        if code and department is not None:
            siblings = Section.objects.filter(parent=parent) if parent is not None else Section.objects.filter(department=department, parent__isnull=True)
            duplicates = siblings.filter(code=code)
            if instance is not None:
                duplicates = duplicates.exclude(pk=instance.pk)
            if duplicates.exists():
                message = 'Бу юқори бўлимда шундай ID ли ички бўлим аллақачон мавжуд.' if parent is not None else 'Бу цехда шундай ID ли асосий бўлим аллақачон мавжуд.'
                raise serializers.ValidationError({'code': message})

        # Ички бўлимлар: ота шу цехда бўлиши, ўзи/ўз ичкиларига ўтказиб бўлмайди, чуқурлик чекланган.
        if parent is not None:
            index = self._index()
            if department is not None and parent.department_id != department.pk:
                raise serializers.ValidationError({'parent_id': 'Юқори бўлим танланган цехга тегишли эмас.'})
            if instance is not None:
                if parent.pk == instance.pk or parent.pk in index.descendants(instance.pk):
                    raise serializers.ValidationError({'parent_id': 'Бўлимни ўзига ёки ўзининг ички бўлимига бириктириб бўлмайди.'})
            below = index.height(instance.pk) + 1 if instance is not None else 1
            if index.depth(parent.pk) + below > MAX_SECTION_DEPTH - 1:   # 10 поғона = чуқурлик 0…9
                raise serializers.ValidationError({'parent_id': f'Бўлимлар {MAX_SECTION_DEPTH} поғонадан ортиқ ичма-ич жойлаша олмайди.'})

        # Ички бўлимлари бор бўлимни бошқа цехга ўтказсак, улар ота билан бирга қолмайди.
        if (instance is not None and department is not None and department.pk != instance.department_id
                and instance.children.exists()):
            raise serializers.ValidationError({'department_id': 'Ички бўлимлари бор бўлимни бошқа цехга ўтказиб бўлмайди.'})
        return attrs


class StaffPositionSerializer(serializers.ModelSerializer):
    # department/section задаются только при создании: должность не «переезжает» между единицами.
    department_id = serializers.PrimaryKeyRelatedField(
        queryset=Department.objects.all(), source='department', required=False, allow_null=True,
    )
    section_id = serializers.PrimaryKeyRelatedField(
        queryset=Section.objects.select_related('department'), source='section', required=False, allow_null=True,
    )
    # Дробные ставки допустимы (0,5 / 0,25 / 1,5): сотых долей достаточно, ответ — числом (не строкой), как раньше.
    staff_count = serializers.DecimalField(
        max_digits=9, decimal_places=2, min_value=Decimal('0.01'), required=False, coerce_to_string=False,
        error_messages={
            'invalid': 'Штатлар сонини сон билан киритинг (масалан, 1 ёки 0.5).',
            'min_value': 'Штатлар сони 0.01 дан кам бўлмаслиги керак.',
            'max_decimal_places': 'Вергулдан кейин энг кўпи билан 2 та рақам киритиш мумкин (масалан, 0.25).',
            'max_digits': 'Штатлар сони жуда катта.',
            'max_whole_digits': 'Штатлар сони жуда катта.',
        },
    )
    salary = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal('0'), required=False, allow_null=True,
    )
    occupied = serializers.SerializerMethodField()
    vacant = serializers.SerializerMethodField()

    class Meta:
        model = StaffPosition
        fields = ['id', 'department_id', 'section_id', 'name', 'name_latin', 'staff_count', 'salary', 'occupied', 'vacant']

    def _occupied_for(self, obj):
        # Список передаёт готовую статистику в context; для одиночных ответов
        # (создание/правка) считаем один раз и кладём обратно в context.
        stats = self.context.get('staff_stats')
        if stats is None:
            stats = self.context['staff_stats'] = collect_staff_stats()
        return stats.occupied_for(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Лотинчаси киритилмаган бўлса — шу номли ходим лавозимининг лотинчаси (Excel импортидан; staff.staff_position_latin):
        # лотин тилида штат саҳифаси шуни кўрсатади, таҳрирлаш ойнасида эса у тайёр туради. Рўйхат учун бир марта ҳисобланади.
        if not data.get('name_latin'):
            names = self.context.get('position_latin_names')
            if names is None:
                names = self.context['position_latin_names'] = position_latin_names()
            data['name_latin'] = names.get(normalize_position(instance.name), '')
        return data

    def get_occupied(self, obj):
        # Сумма долей ставки (1 + 0,5): числом, 3 а не 3.0.
        return plain_number(self._occupied_for(obj))

    def get_vacant(self, obj):
        return vacant_places(obj.staff_count, self._occupied_for(obj))

    def validate_name(self, value):
        value = ' '.join((value or '').split())
        if not value:
            raise serializers.ValidationError('Лавозим номини киритинг.')
        return value

    def validate_name_latin(self, value):
        return latin_value(value)

    def validate(self, attrs):
        if self.instance is not None:
            attrs.pop('department', None)
            attrs.pop('section', None)
            department = self.instance.department
            section = self.instance.section
        else:
            department = attrs.get('department')
            section = attrs.get('section')
            if section is not None:
                if department is not None and department.pk != section.department_id:
                    raise serializers.ValidationError('Танланган бўлим бошқа цехга тегишли.')
                if is_no_staff_section_name(section.name):
                    raise serializers.ValidationError('Бу бўлим учун штат ажратилмайди: лавозим қўшиб бўлмайди.')
                department = section.department
                attrs['department'] = department
            if department is None:
                raise serializers.ValidationError('Цех ёки бўлимни танланг.')

        # Бир цех/бўлимда бир хил номли лавозимни яна қўшиш мумкин: такрор текширилмайди
        # (ходим ўзи қўшилган қаторга бириктирилади — Employee.staff_position; staff.distribute_unbound).
        return attrs


class UniqueTabelValidator(UniqueValidator):
    """Рақам архивдаги ходимники бўлса, шуни айтади: у рўйхатда кўринмайди ва «аллақачон қўшилган» тушунарсиз бўларди."""

    def __call__(self, value, serializer_field):
        try:
            super().__call__(value, serializer_field)
        except serializers.ValidationError:
            if Employee.objects.filter(tabel_number=value, is_deleted=True, archive_record__isnull=False).exists():
                raise serializers.ValidationError('Бу табель рақами архивдаги ходимга тегишли.', code='unique')
            raise


PASSPORT_SERIES_RE = re.compile(r'[A-Z]{2,3}')
PASSPORT_NUMBER_RE = re.compile(r'[0-9]{7}')
# Кирилл клавиатурасида ёзилган, кўриниши бир хил ҳарфлар: «АВ» → «AB».
PASSPORT_LOOKALIKES = str.maketrans('АВЕКМНОРСТУХ', 'ABEKMHOPCTYX')


class EmployeeSerializer(serializers.ModelSerializer):
    department = DepartmentSerializer(read_only=True)
    section = SectionSerializer(read_only=True)
    position_category = PositionCategorySerializer(read_only=True)
    employee_category = EmployeeCategorySerializer(read_only=True)
    tabel_number = serializers.CharField(
        validators=[
            UniqueTabelValidator(
                queryset=Employee.objects.all(),
                message='Бундай табель рақамли ходим аллақачон қўшилган.',
            )
        ]
    )
    date_of_birth = BlankableDateField(
        required=False,
        allow_null=True,
        input_formats=EMPLOYEE_DATE_INPUT_FORMATS,
        format=EMPLOYEE_DATE_OUTPUT_FORMAT,
    )
    # Паспорт фақат ёзилади: бу serializer жавобини TB ва оддий ходим ҳам олади. Қийматни саҳифа шаблони кўрсатади
    # (partials/passport_inputs.html, администратор ва HR). Узунлигини validate_* текширади.
    passport_series = serializers.CharField(write_only=True, required=False, allow_blank=True)
    passport_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    surname = serializers.CharField(required=False, allow_blank=True)
    gender = serializers.ChoiceField(
        choices=Employee._meta.get_field('gender').choices,
        required=False,
        allow_blank=True,
    )
    phone_number_1 = serializers.CharField(required=False, allow_blank=True)
    phone_number_2 = serializers.CharField(required=False, allow_blank=True)
    clothe_size = serializers.CharField(required=False, allow_blank=True)
    date_of_employment = BlankableDateField(
        required=False,
        allow_null=True,
        input_formats=EMPLOYEE_DATE_INPUT_FORMATS,
        format=EMPLOYEE_DATE_OUTPUT_FORMAT,
    )
    # Буйруқ ҳам паспорт каби фақат ёзилади; қийматни partials/hire_order_inputs.html кўрсатади.
    hire_order_number = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=50)
    hire_order_date = BlankableDateField(write_only=True, required=False, allow_null=True, input_formats=EMPLOYEE_DATE_INPUT_FORMATS)
    date_of_change_position = BlankableDateField(
        required=False,
        allow_null=True,
        input_formats=EMPLOYEE_DATE_INPUT_FORMATS,
        format=EMPLOYEE_DATE_OUTPUT_FORMAT,
    )
    department_id = serializers.PrimaryKeyRelatedField(
        queryset=Department.objects.all(),
        source='department',
        write_only=True,
        required=False,
        allow_null=True,
    )
    section_id = serializers.PrimaryKeyRelatedField(
        queryset=Section.objects.all(),
        source='section',
        write_only=True,
        required=False,
        allow_null=True,
    )
    position_category_id = serializers.PrimaryKeyRelatedField(
        queryset=PositionCategory.objects.all(),
        source='position_category',
        write_only=True,
        required=False,
        allow_null=True,
    )
    employee_category_id = serializers.PrimaryKeyRelatedField(
        queryset=EmployeeCategory.objects.all(),
        source='employee_category',
        write_only=True,
        required=False,
        allow_null=True,
    )
    department_name = serializers.CharField(write_only=True, required=False, allow_blank=True)
    section_name = serializers.CharField(write_only=True, required=False, allow_blank=True)
    boss_full_name = serializers.CharField(write_only=True, required=False, allow_blank=True)
    # Штат қатори: ходим айнан шунга бириктирилади (Employee.staff_position), бир хил номли қаторлар бўлса ҳам ўзида туради.
    # Яратишда («Штат» саҳифасидаги «Янги ходим») — цех, бўлим ёки лавозим формада ўзгартирилган бўлса (қаторга мос эмас),
    # эътиборга олинмайди: ходим оддийгина яратилади.
    # Ўзгартиришда (карточкадаги «Лавозим» рўйхати, 2026-12-29) — лавозим номи шу қатордан олинади; қатор бошқа
    # бўлинманики ёки унда бўш иш ўрни бўлмаса — 400. Юборилмаса ёки бўш бўлса — штатдаги ўрнига тегилмайди.
    staff_position_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    # Шогирд (фақат ўзгартиришда, staff_position_id билан бирга): лавозим = штат лавозими + шу матн («Иш юритувчи шогирди»).
    # Бўш иш ўрни талаб қилинмайди ва ходим штат ўрнини банд қилмайди (staff.apprentice_position).
    position_suffix = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=100)
    position_suffix_latin = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=100)
    full_name = serializers.SerializerMethodField()
    # Лотин тилида кўринадиган тўлиқ исм: ҳар бир қисмнинг *_latin и, киритилмаган бўлса кириллчаси (API_LATIN.md).
    full_name_latin = serializers.SerializerMethodField()
    base_image_url = serializers.SerializerMethodField()
    # Рўйхатлар учун кичик превью (employees/thumbnails.py); base_image_url — асл фото, ўзгармайди (TB, Face ID).
    base_image_thumb_url = serializers.SerializerMethodField()
    base_image = SanitizedImageField(required=False, allow_null=True)
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    password_confirm = serializers.CharField(write_only=True, required=False, allow_blank=True)
    role = serializers.ChoiceField(choices=ROLE_CHOICES, default=ROLE_USER, write_only=True, required=False)
    # Иш ҳолати: бўш/null — оддий «Фаол» (ишда); қолганлари — таътил, хизмат сафари, касаллик, бола парвариши.
    work_status = serializers.ChoiceField(
        choices=WORK_STATUS_CHOICES, required=False, allow_null=True, allow_blank=True,
        error_messages={'invalid_choice': 'Номаълум ҳолат танланган.'},
    )
    # Ўринбосар (ходим таътил/сафар/касаллик/… ҳолатида бўлганда унинг ўрнига ишлайдиган, шу цехдаги ходим): фақат ёзиш.
    # Юборилмаса — ўзгармайди; бўш/null — олиб ташланади. Ходим «Фаол» бўлса, ўринбосар керак эмас ва ёзув ўчади.
    replacement_employee_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    # Иш тартиби: ўқишда {id, name}, ёзишда work_schedule_id (бўш/null — танланмаган).
    work_schedule = WorkScheduleSerializer(read_only=True)
    work_schedule_id = serializers.PrimaryKeyRelatedField(
        queryset=WorkSchedule.objects.all(),
        source='work_schedule',
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Employee
        fields = [
            'id',
            'source_system',
            'external_id',
            'first_name',
            'last_name',
            'surname',
            'full_name',
            'full_name_latin',
            # Лотинча (янги алифбо) қийматлар: бўш — киритилмаган, лотин тилида кириллчаси кўрсатилади (автоматик ўгирилмайди).
            'first_name_latin',
            'last_name_latin',
            'surname_latin',
            'position_latin',
            'tabel_number',
            'gender',
            'date_of_birth',
            'passport_series',
            'passport_number',
            'special_clothing_size',
            'clothe_size',
            'shoe_size',
            'jacket_size',
            'tshirt_size',
            'phone_number_1',
            'phone_number_2',
            'login',
            'password',
            'password_confirm',
            'role',
            'base_image',
            'base_image_url',
            'base_image_thumb_url',
            'department',
            'section',
            'department_id',
            'section_id',
            'department_name',
            'section_name',
            'boss_full_name',
            'staff_position_id',
            'position_suffix',
            'position_suffix_latin',
            'position',
            'position_category',
            'position_category_id',
            'employee_category',
            'employee_category_id',
            'grade',
            'date_of_employment',
            'hire_order_number',
            'hire_order_date',
            'date_of_change_position',
            'slug',
            'is_active',
            'work_status',
            'replacement_employee_id',
            'work_schedule',
            'work_schedule_id',
            'is_deleted',
            'requires_face_id_checkout',
            'metadata',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['slug', 'created_at', 'updated_at', 'password_hash']

    def validate_work_status(self, value):
        return value or None   # бўш қатор ва null — «ишда» (NULL сақланади)

    def validate_passport_series(self, value):
        value = ''.join(value.split()).upper().translate(PASSPORT_LOOKALIKES)
        if value and not PASSPORT_SERIES_RE.fullmatch(value):
            raise serializers.ValidationError('2 ёки 3 та лотин ҳарфи бўлиши керак (масалан, AA).')
        return value

    def validate_passport_number(self, value):
        value = ''.join(value.split())
        if value and not PASSPORT_NUMBER_RE.fullmatch(value):
            raise serializers.ValidationError('7 та рақам бўлиши керак (масалан, 1234567).')
        return value

    def _check_passport_is_complete(self, attrs):
        """Серия ва рақам бирга киритилади (ёки иккаласи ҳам бўш)."""
        if 'passport_series' not in attrs and 'passport_number' not in attrs:
            return
        series, number = (
            attrs.get(name, getattr(self.instance, name, '')) for name in ('passport_series', 'passport_number')
        )
        if series and not number:
            raise serializers.ValidationError({'passport_number': 'Паспорт рақамини ҳам киритинг.'})
        if number and not series:
            raise serializers.ValidationError({'passport_series': 'Паспорт сериясини ҳам киритинг.'})

    def validate_first_name_latin(self, value):
        return latin_value(value)

    def validate_last_name_latin(self, value):
        return latin_value(value)

    def validate_surname_latin(self, value):
        return latin_value(value)

    def validate_position_latin(self, value):
        return latin_value(value)

    def validate_grade(self, value):
        value = (value or '').strip()
        if not value:
            return None   # бўш — разряд йўқ (NULL сақланади)
        match = GRADE_RE.fullmatch(value)
        if not match:
            raise serializers.ValidationError('Даража 1–2 хонали рақам бўлиши керак, охирида «*» қўйиш мумкин (масалан: 12 ёки 12*).')
        digits, star = match.groups()
        return f'{int(digits)}{star}'   # «04» → «4», «04*» → «4*»

    def validate(self, attrs):
        # TB ходимларни қайта синхронлаганда is_deleted=false юборади (upsert): архивдаги ходим ўзи «тирилиб» қолмасин
        # ва унинг архивдаги маълумотлари ўзгармасин.
        if self.instance is not None and is_archived(self.instance):
            raise serializers.ValidationError({'detail': 'Ходимнинг меҳнат шартномаси бекор қилинган: архивдаги маълумотни ўзгартириб бўлмайди.'})
        self._check_passport_is_complete(attrs)
        # «Фаол эмас» ходимда таътил/сафар ҳолати бўлмайди: у ишдан чиққан.
        is_active = attrs.get('is_active', self.instance.is_active if self.instance is not None else True)
        if not is_active:
            attrs['work_status'] = None   # фаол эмас қилинса, эски ҳолат (масалан, таътил) ҳам тозаланади
        department = attrs.get('department', getattr(self.instance, 'department', None))
        section = attrs.get('section', getattr(self.instance, 'section', None))
        if department and section and section.department_id != department.id:
            raise serializers.ValidationError({'section_id': 'Бўлим танланган цехга тегишли эмас.'})
        self._replacement_change = self._resolve_replacement_change(attrs, is_active, department)

        password = attrs.get('password', '')
        password_confirm = attrs.get('password_confirm', '')
        if password or password_confirm:
            if password != password_confirm:
                raise serializers.ValidationError({'password_confirm': 'Пароллар мос келмайди.'})
            problems = password_problems(password.strip())
            if problems:
                raise serializers.ValidationError({'password': problems})

        trusted = is_trusted_writer(self)
        role = attrs.get('role')
        if role is not None and role != ROLE_USER and not trusted:
            # Ходим яратишда «Администратор»/«HR» ролини фақат администратор беради.
            raise PermissionDenied('Ролни фақат администратор бера олади.')
        linked_user = getattr(self.instance, 'user', None)
        if linked_user is not None and is_privileged_account(linked_user) and not trusted:
            changing = []
            if password:
                changing.append('password')
            if 'login' in attrs and (attrs['login'] or '').strip() != (self.instance.login or ''):
                changing.append('login')
            if 'is_active' in attrs and attrs['is_active'] != self.instance.is_active:
                changing.append('is_active')
            if changing:
                raise PermissionDenied('Администратор ёки HR менежер ходимининг логини, пароли ва ҳолатини фақат администратор ўзгартира олади.')

        login = attrs.get('login', '').strip()
        if login and login != (getattr(self.instance, 'login', '') or ''):
            problem = login_problem(login)
            if problem:
                raise serializers.ValidationError({'login': problem})
        if login:
            qs = Employee.objects.filter(login=login)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'login': 'Бундай логинли ходим аллақачон мавжуд.'})
            user_qs = AuthUser.objects.filter(username=login)
            if self.instance and self.instance.user_id:
                user_qs = user_qs.exclude(pk=self.instance.user_id)
            if user_qs.exists():
                raise serializers.ValidationError({'login': 'Бундай логинли фойдаланувчи аллақачон мавжуд.'})

        return attrs

    def _resolve_replacement_change(self, attrs, is_active, department):
        """`replacement_employee_id` ни attrs дан олиб, ('clear', None) / ('set', ходим) / None (ўзгармайди) қайтаради."""
        if 'replacement_employee_id' not in attrs:
            return None
        substitute_id = attrs.pop('replacement_employee_id')
        if substitute_id is None:
            return ('clear', None)
        if self.instance is None:
            raise serializers.ValidationError({'replacement_employee_id': 'Ўринбосарни ходим яратилгандан кейин тайинланг.'})
        work_status = attrs.get('work_status', self.instance.work_status)
        if is_active and not work_status:
            return ('clear', None)   # ходим «Фаол»: ўрни бўшамайди, ўринбосар керак эмас
        try:
            return ('set', resolve_substitute(substitute_id, absent=self.instance, department=department))
        except ReplacementError as error:
            raise serializers.ValidationError({'replacement_employee_id': str(error)})

    def _apply_replacement(self, employee):
        """Ходим «Фаол» бўлса ўринбосар ёзуви ўчади; акс ҳолда танлов (бор бўлса) сақланади ёки олиб ташланади."""
        change = getattr(self, '_replacement_change', None)
        if employee.status_key == STATUS_WORKING or (change is not None and change[0] == 'clear'):
            clear_replacement(employee)
        elif change is not None:
            # «Ким тайинлаган» — веб-саҳифада кирган администратор/HR. Сервис калити (бошқа тизим, табелчи номидан ҳам)
            # ES ҳисоби эмас: бўш қолади (ким қилгани хавфсизлик журналида).
            assigned_by = getattr(self.context.get('request'), 'user', None)
            set_replacement(employee, change[1], assigned_by if getattr(assigned_by, 'pk', None) else None)

    def _clone_uploaded_image(self, uploaded_file, fallback_name):
        if uploaded_file in (None, serializers.empty):
            return None

        file_name = os.path.basename(getattr(uploaded_file, 'name', '') or fallback_name)
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        content = uploaded_file.read()
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(0)
        return ContentFile(content, name=file_name)

    def _sync_profile_face_image(self, profile, uploaded_file):
        if profile is None:
            return
        if uploaded_file is None:
            profile.face_image = None
            profile.save(update_fields=['face_image'])
            return

        profile.face_image = self._clone_uploaded_image(uploaded_file, 'profile-face.jpg')
        profile.save(update_fields=['face_image'])

    def create(self, validated_data):
        department_name = validated_data.pop('department_name', '').strip()
        section_name = validated_data.pop('section_name', '').strip()
        boss_full_name = validated_data.pop('boss_full_name', '').strip()
        staff_position_id = validated_data.pop('staff_position_id', None)
        validated_data.pop('position_suffix', None)
        validated_data.pop('position_suffix_latin', None)
        password = validated_data.pop('password', '').strip()
        validated_data.pop('password_confirm', None)
        department, section = self._resolve_department_section(
            validated_data.get('department'),
            validated_data.get('section'),
            department_name,
            section_name,
            boss_full_name,
        )
        validated_data['department'] = department
        validated_data['section'] = section
        staff_position = self._matching_staff_position(staff_position_id, validated_data)
        if staff_position is not None:
            validated_data['staff_position'] = staff_position
            # Лотинчаси юборилмаган бўлса (кирилл тилидаги саҳифада майдон йўқ) — штатга қўйишдагидек қатор лотинчаси.
            if 'position_latin' not in validated_data:
                validated_data['position_latin'] = staff_position_latin(staff_position)
        if password:
            validated_data['password_hash'] = make_password(password)

        login_value = validated_data.get('login', '').strip()
        role_value = validated_data.pop('role', ROLE_USER)
        if login_value:
            auth_user = create_login_user(
                username=login_value,
                first_name=validated_data.get('first_name', ''),
                last_name=validated_data.get('last_name', ''),
                password=password,
                is_active=validated_data.get('is_active', True),
            )
            UserProfile.objects.create(user=auth_user, role=role_value)
            validated_data['user'] = auth_user

        base_image = validated_data.get('base_image', serializers.empty)
        employee = super().create(validated_data)
        if base_image is not serializers.empty and employee.user_id:
            self._sync_profile_face_image(employee.user.profile, base_image)
        return employee

    @transaction.atomic
    def update(self, instance, validated_data):
        department_name = validated_data.pop('department_name', '').strip()
        section_name = validated_data.pop('section_name', '').strip()
        boss_full_name = validated_data.pop('boss_full_name', '').strip()
        staff_position_id = validated_data.pop('staff_position_id', None)
        suffix = ' '.join(validated_data.pop('position_suffix', '').split())
        suffix_latin = validated_data.pop('position_suffix_latin', None)   # None — юборилмаган (кирилл тилидаги саҳифа)
        password = validated_data.pop('password', '').strip()
        login_value = validated_data.get('login', instance.login).strip()
        is_active = validated_data.get('is_active', instance.is_active)
        validated_data.pop('password_confirm', None)
        department, section = self._resolve_department_section(
            validated_data.get('department', instance.department),
            validated_data.get('section', instance.section),
            department_name,
            section_name,
            boss_full_name,
        )
        validated_data['department'] = department
        validated_data['section'] = section
        if staff_position_id:
            self._choose_staff_position(instance, staff_position_id, validated_data, suffix, suffix_latin)
        elif suffix:
            raise serializers.ValidationError({'position_suffix': 'Аввал штатдаги лавозимни танланг.'})
        linked_user = instance.user
        base_image = validated_data.get('base_image', serializers.empty)

        if login_value and linked_user is None:
            role_value = ROLE_USER
            if instance.user_id:
                role_value = instance.user.profile.role

            linked_user = create_login_user(
                username=login_value,
                first_name=validated_data.get('first_name', instance.first_name),
                last_name=validated_data.get('last_name', instance.last_name),
                password=password,
                is_active=is_active,
            )
            UserProfile.objects.create(user=linked_user, role=role_value)
            validated_data['user'] = linked_user
            if password:
                validated_data['password_hash'] = linked_user.password
        elif linked_user is not None:
            if login_value:
                linked_user.username = login_value
            linked_user.first_name = validated_data.get('first_name', instance.first_name)
            linked_user.last_name = validated_data.get('last_name', instance.last_name)
            linked_user.is_active = is_active
            if password:
                linked_user.set_password(password)
                validated_data['password_hash'] = linked_user.password
            linked_user.save()

        if password and 'password_hash' not in validated_data:
            validated_data['password_hash'] = make_password(password)
        employee = super().update(instance, validated_data)
        if base_image is not serializers.empty and employee.user_id:
            self._sync_profile_face_image(employee.user.profile, base_image)
        self._apply_replacement(employee)
        return employee

    @staticmethod
    def _choose_staff_position(instance, staff_position_id, validated_data, suffix='', suffix_latin=None):
        """Карточкада танланган штат лавозими: лавозим номи, лотинчаси ва қаторга бириктириш validated_data га ёзилади.

        Бўш иш ўрни бўлмаса — 400. Ходимнинг ўзи турган қатор текширилмайди: бу жойни у аллақачон банд қилган.
        suffix («шогирди») берилса — шогирд: штат ўрни керак эмас ва у қаторга бириктирилмайди.
        """
        # Қатор қулфланади: бир вақтда сақланган икки ходим битта бўш жойга тушмасин. of=('self',) — section бўш бўлиши мумкин.
        position = (
            StaffPosition.objects.select_for_update(of=('self',)).select_related('section').filter(pk=staff_position_id).first()
        )
        if position is None:
            raise serializers.ValidationError({'staff_position_id': 'Лавозим штат жадвалида топилмади. Саҳифани янгилаб, қайта танланг.'})
        if (
            position.department_id != getattr(validated_data['department'], 'pk', None)
            or position.section_id != getattr(validated_data['section'], 'pk', None)
        ):
            raise serializers.ValidationError({'staff_position_id': 'Лавозим танланган цех ёки бўлим штатига тегишли эмас.'})
        if position.section_id and is_no_staff_section_name(position.section.name):
            raise serializers.ValidationError({'staff_position_id': 'Лавозимни штатдан танлаб бўлмайди: бу бўлим учун штат ажратилмайди.'})
        if suffix:
            try:
                name, latin = apprentice_position(position, suffix, ' '.join((suffix_latin or '').split()))
            except ValueError as error:
                raise serializers.ValidationError({'position_suffix': str(error)}) from None
            if suffix_latin is None:   # лотинча майдон йўқ эди: номи ўша бўлса ўзиники, акс ҳолда шу номли ходимлардагиси
                same_name = normalize_position(instance.position) == normalize_position(name)
                latin = (instance.position_latin if same_name else '') or position_latin_names().get(normalize_position(name), '')
            validated_data.update(position=name, position_latin=latin, staff_position=None)
            return
        if position.pk != current_staff_position_id(instance):
            problem = staff_vacancy_problem(position, employee_rate(instance))
            if problem:
                raise serializers.ValidationError({'staff_position_id': problem})
        same_name = normalize_position(instance.position) == normalize_position(position.name)
        validated_data['position'] = position.name
        # Лотинчаси — штатга қўйишдагидек (staff.assign_employee_to_position): эски лавозимники янгисига ёпишмасин.
        if position.name_latin or not (same_name and instance.position_latin):
            validated_data['position_latin'] = staff_position_latin(position)
        validated_data['staff_position'] = position

    @staticmethod
    def _matching_staff_position(staff_position_id, validated_data):
        """Штат қатори — фақат ходимнинг цехи, бўлими ва лавозими (номи) унга мос бўлса; акс ҳолда None."""
        if not staff_position_id:
            return None
        position = StaffPosition.objects.filter(pk=staff_position_id).first()
        department = validated_data.get('department')
        section = validated_data.get('section')
        if (
            position is None
            or position.department_id != getattr(department, 'pk', None)
            or position.section_id != getattr(section, 'pk', None)
            or normalize_position(position.name) != normalize_position(validated_data.get('position'))
        ):
            return None
        return position

    def _resolve_department_section(self, department, section, department_name, section_name, boss_full_name):
        if department is None and department_name:
            department, _ = Department.objects.get_or_create(
                name=department_name,
                defaults={'boss_full_name': boss_full_name},
            )
            if boss_full_name and department.boss_full_name != boss_full_name:
                department.boss_full_name = boss_full_name
                department.save(update_fields=['boss_full_name'])

        if section is None and department is not None and section_name:
            section, _ = Section.objects.get_or_create(
                department=department,
                name=section_name,
            )

        return department, section

    def get_full_name(self, obj):
        return str(obj)

    def get_full_name_latin(self, obj) -> str:
        return employee_latin_full_name(obj)

    def get_base_image_url(self, obj):
        if not obj.base_image:
            return None

        request = self.context.get('request')
        if request is None:
            return obj.base_image.url
        return request.build_absolute_uri(obj.base_image.url)

    def get_base_image_thumb_url(self, obj):
        return thumbnail_url(obj.base_image, self.context.get('request'))


class EmployeeUpsertSerializer(EmployeeSerializer):
    class Meta(EmployeeSerializer.Meta):
        read_only_fields = ['slug', 'created_at', 'updated_at']


class TimekeeperManagedEmployeeSerializer(EmployeeSerializer):
    """Бошқа тизим табелчи номидан ходимни ўзгартирганда (timekeeper_api.py): табелчига берилмайдиган нарсалар шу ерда ўчади.

    - Цех доим табелчининг цехи (view уни context['timekeeper_department'] да беради): бошқа цехга ўтказиб ҳам, бошқа цех
      ходимини ҳам ўзгартириб бўлмайди.
    - Ҳисоб (логин, парол, рол), Face ID чиқиш белгиси, интеграция майдонлари ва цех/бўлим номи орқали цех яратиш ўзгармайди.
    - Администратор ёки HR ҳисобига боғланган ходимга тегилмайди (уни фақат администратор бошқаради).
    """

    IGNORED_FIELDS = (
        'role', 'department_name', 'section_name', 'boss_full_name', 'requires_face_id_checkout',
        'source_system', 'external_id', 'metadata',
    )
    ACCOUNT_FIELDS = ('login', 'password', 'password_confirm')

    def validate(self, attrs):
        department = self.context.get('timekeeper_department')
        if department is None:
            raise PermissionDenied('Сизда ходимларни бошқариш ҳуқуқи йўқ.')
        for name in self.IGNORED_FIELDS:
            attrs.pop(name, None)
        if self.instance is not None:
            if self.instance.department_id != department.id:
                raise PermissionDenied('Бу ходим сизнинг цехингизга тегишли эмас.')
            if is_privileged_account(self.instance.user):
                raise PermissionDenied('Администратор ёки HR менежер ходимини фақат администратор ўзгартира олади.')
            for name in self.ACCOUNT_FIELDS:
                attrs.pop(name, None)
        requested = attrs.get('department')
        if requested is not None and requested.id != department.id:
            raise serializers.ValidationError({'department_id': 'Ходимни бошқа цехга ўтказиб бўлмайди.'})
        attrs['department'] = department
        return super().validate(attrs)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['is_protected'] = is_privileged_account(instance.user)   # администратор/HR ходими: уни ўзгартириб бўлмайди (403)
        return data
