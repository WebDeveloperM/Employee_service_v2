"""«Амаллар тарихи»: ким, қачон, нимани ўзгартирганини AuditLog га ўзи ёзиб боради.

Ёзув ҳар бир view да эмас, модел сигналларида олинади — шунинг учун саҳифалар, Excel импорт, «Штат», Django админ ва бошқа
тизимлар (TB, docflow) API си орқали бўлган ўзгаришлар ҳам, кейин қўшиладиган янги саҳифалар ҳам тушиб қолмайди.

- Битта сўровда бир объект бир неча марта сақланса (ходим + ҳисоби + буйруғи), тарихда битта ёзув бўлади.
- Ёзув ўзгариш билан битта транзакцияда: амал бекор бўлса (rollback), тарихда ҳам қолмайди.
- Ҳеч нарса ўзгармаган сақлаш (TB синхронизацияси) ёзилмайди.
- Парол, калит ва шунга ўхшаш қийматлар ёзилмайди — фақат ўзгаргани (SECRET).
- queryset.update() ва bulk_update() сигнал бермайди: уларни bulk_update() / record() билан алоҳида ёзинг.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db import models
from django.db.models.signals import post_delete, post_save, pre_save
from django.utils import timezone

from .authentication import ServiceApiUser
from .models import (
    AUDIT_ROLE_SERVICE, AUDIT_ROLE_SYSTEM, AuditLog, BnpzIdClient, Department, Employee, EmployeeArchive,
    EmployeeBaseImageChangeLog, EmployeeCategory, EmployeeCertificate, EmployeeDocument, EmployeePastEmployment,
    EmployeeReplacement, EmployeeTransfer, EmployeeVacation, PositionCategory, ROLE_ADMIN, Section, StaffPosition, Timekeeper, UserProfile, WORK_STATUS_BUSINESS_TRIP,
    WorkSchedule,
)
from .security import client_ip

TEXT_LIMIT = 500   # битта қиймат учун

# Модел → объект тури. Булардан ташқари моделлар (ҳужжат, буйруқ, ўринбосар…) ходимнинг ёзувига қўшилади.
OBJECT_TYPES = {
    Employee: 'employee',
    Department: 'department',
    Section: 'section',
    StaffPosition: 'staff_position',
    User: 'user',
    PositionCategory: 'position_category',
    EmployeeCategory: 'employee_category',
    WorkSchedule: 'work_schedule',
    BnpzIdClient: 'bnpzid_client',
}
# Хизмат майдонлари: фойдаланувчи амали эмас.
IGNORED = {'id', 'slug', 'created_at', 'updated_at', 'user', 'last_login', 'date_joined', 'is_staff'}
# Қиймати ёзилмайди, фақат «ўзгартирилди».
SECRET = {'password', 'password_hash', 'client_secret', 'metadata'}
LABELS = {
    'password_hash': 'Парол', 'password': 'Парол', 'username': 'Логин', 'first_name': 'Исм', 'last_name': 'Фамилия',
    'email': 'Email', 'is_superuser': 'Суперфойдаланувчи', 'is_active': 'Фаол',
}
NOTES = (
    ('/import-excel/', 'Excel импорт'),
    ('/import-phones/', 'Excel импорт (телефонлар)'),
    ('/import-latin/', 'Excel импорт (лотинча)'),
    ('/admin/', 'Django админ панели'),
)
DELETED_LABEL = Employee._meta.get_field('is_deleted').verbose_name


# ---- Сўров контексти ----
class RequestContext:
    def __init__(self, request):
        self.request = request
        self.entries = {}         # (объект тури, id) → {'pk', 'action', 'changes'}: шу сўровда ёзилганлар
        self.closed_users = set()   # ходими билан бирга ўчирилаётган ҳисоблар: алоҳида ёзилмайди


_context = ContextVar('audit_context', default=None)


class AuditMiddleware:
    """AuthenticationMiddleware дан кейин туради. DRF аниқлаган фойдаланувчи ҳам шу request.user га тушади."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _context.set(RequestContext(request))
        try:
            return self.get_response(request)
        finally:
            _context.reset(token)


@contextmanager
def system_context():
    """Сервернинг ўз амали (масалан, таътил муддати тугади): битта объектга битта ёзув, ким — «Сервер»."""
    token = _context.set(RequestContext(None))
    try:
        yield
    finally:
        _context.reset(token)


def current_username():
    """Ҳозирги сўровни юборган фойдаланувчи; сервис калити ёки сервернинг ўзи бўлса — бўш."""
    context = _context.get()
    return actor_fields(context.request if context else None)['username']


def user_fields(user):
    if not getattr(user, 'pk', None):
        return {'username': '', 'user_name': '', 'role': ''}
    employee = getattr(user, 'employee', None)
    profile = getattr(user, 'profile', None)
    role = profile.role if profile is not None else ''
    return {
        'username': user.get_username(),
        'user_name': (str(employee) if employee is not None else user.get_full_name())[:255],
        'role': ROLE_ADMIN if user.is_superuser else role,
    }


def actor_fields(request):
    if request is None:
        return {'username': '', 'user_name': '', 'role': AUDIT_ROLE_SYSTEM, 'ip': ''}
    user = getattr(request, 'user', None)
    fields = user_fields(user)
    if isinstance(user, ServiceApiUser):
        match = getattr(request, 'resolver_match', None)
        tabel = match.kwargs.get('timekeeper_tabel') if match else ''   # docflow табелчи номидан (timekeeper_api.py)
        fields = {'username': '', 'user_name': f'Табелчи: {tabel}'[:255] if tabel else '', 'role': AUDIT_ROLE_SERVICE}
    return fields | {'ip': client_ip(request)[:45]}


def request_note(request):
    path = getattr(request, 'path', '') or ''
    return next((note for part, note in NOTES if part in path), '')


# ---- Ёзиш ----
def record(action, object_type='', object_id=None, object_name='', changes=(), *, request=None, note='', actor=None):
    """Мустақил ёзув (ўзгариш билан боғланмаган амал: кириш, экспорт, ҳужжатни очиш). request — Django ёки DRF сўрови."""
    if request is None:
        context = _context.get()
        request = context.request if context else None
    return AuditLog.objects.create(**{
        **actor_fields(request), **(actor or {}),
        'action': action, 'object_type': object_type, 'object_id': object_id, 'object_name': str(object_name)[:500],
        'changes': list(changes), 'note': (note or request_note(request))[:255],
    })


def merge_changes(old, new):
    """Бир хил майдон: биринчи эски қиймат ва охирги янги қиймат. Ўз ҳолига қайтгани тушиб қолади."""
    merged = {change['field']: change for change in old}
    for change in new:
        previous = merged.get(change['field'])
        merged[change['field']] = {**change, 'old': previous['old']} if previous else change
    return [change for change in merged.values() if change['old'] != change['new']]


def merge_action(old, new):
    if new == 'update' or (old == 'create' and new != 'delete'):
        return old
    return new


def track(object_type, object_id, name, action, changes, note=''):
    """Объектнинг ўзгариши: шу сўровда у ҳақда ёзув бўлса, ўшанга қўшилади."""
    changes = [change for change in changes if change['old'] != change['new']]
    if action == 'update' and not changes:
        return
    context = _context.get()
    key = (object_type, object_id)
    entry = context.entries.get(key) if context else None
    if entry is not None:
        merged = merge_changes(entry['changes'], changes)
        merged_action = merge_action(entry['action'], action)
        if merged_action in ('dismiss', 'rehire'):
            merged = [change for change in merged if change['field'] != DELETED_LABEL]   # амалнинг ўзи буни билдиради
        if merged_action == 'update' and not merged:   # қиймат шу сўровнинг ўзида аслига қайтган
            AuditLog.objects.filter(pk=entry['pk']).delete()
            del context.entries[key]
            return
        fields = {'action': merged_action, 'changes': merged, 'object_name': name[:500]} | ({'note': note[:255]} if note else {})
        if AuditLog.objects.filter(pk=entry['pk']).update(**fields):
            entry.update(action=merged_action, changes=merged)
            return
        # Ёзув савепоинт билан бирга бекор бўлган: ундаги ўзгаришлар ҳам сақланмаган.
    created = record(action, object_type, object_id, name, changes, note=note)
    if context:
        context.entries[key] = {'pk': created.pk, 'action': action, 'changes': changes}


def absorb_user_entry(user_id):
    """Ходим билан бирга очилган ҳисоб ходимнинг ёзувига қўшилади (алоҳида «Фойдаланувчи қўшилди» қолмайди)."""
    context = _context.get()
    entry = context.entries.pop(('user', user_id), None) if context and user_id else None
    if entry is None or not AuditLog.objects.filter(pk=entry['pk']).delete()[0]:
        return []
    return entry['changes']


# ---- Қийматлар ----
def change(field, old, new, ui=False):
    item = {'field': str(field), 'old': str(old or '')[:TEXT_LIMIT], 'new': str(new or '')[:TEXT_LIMIT]}
    return item | {'ui': True} if ui else item


def object_name(instance):
    if isinstance(instance, Employee):
        return f'{instance} · {instance.tabel_number}'
    if isinstance(instance, User):
        return instance.username
    if isinstance(instance, Section):
        return f'{instance.department.name} / {instance.name}'
    if isinstance(instance, StaffPosition):
        unit = f' / {instance.section.name}' if instance.section_id else ''
        return f'{instance.name} ({instance.department.name}{unit})'
    return getattr(instance, 'name', '') or str(instance)


def related_name(field, value):
    if value is None:
        return ''
    related = field.related_model._base_manager.filter(pk=value).first()
    if related is None:
        return f'№{value}'
    if isinstance(related, StaffPosition):
        return f'{related.name} (штат қатори №{related.pk})'
    return getattr(related, 'name', '') or str(related)


def shown(field, value):
    """(матн, ui): қийматнинг тарихда кўринадиган ҳолати."""
    if field.choices:
        return str(dict(field.flatchoices).get(value, value or '')), True
    if isinstance(field, models.BooleanField):
        return ('Ҳа' if value else 'Йўқ'), True
    if value in (None, ''):
        return '', False
    value = field.to_python(value)
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime('%d/%m/%Y %H:%M'), False
    if isinstance(value, date):
        return value.strftime('%d/%m/%Y'), False
    if isinstance(value, Decimal):
        return f'{value.normalize():f}'.replace('.', ','), False
    return ' '.join(str(value).split()), False


def label(field):
    return LABELS.get(field.name) or str(field.verbose_name)


def tracked_fields(instance, update_fields=None):
    names = None if update_fields is None else set(update_fields)
    return [
        field for field in instance._meta.concrete_fields
        if field.name not in IGNORED and (names is None or field.name in names or field.attname in names)
        and field.attname in instance.__dict__   # defer() қилинган майдон ўзгармаган
    ]


def field_change(field, instance, old):
    """old — базадаги аввалги қаторнинг қийматлари (attname → қиймат); янги объектда None."""
    value = getattr(instance, field.attname)
    creating = old is None
    before = None if creating else old[field.attname]
    if field.name in SECRET:
        if creating:
            is_set = bool(value) and not (isinstance(instance, User) and not instance.has_usable_password())
            return change(label(field), '', 'киритилди', ui=True) if is_set else None
        if before == value:
            return None
        return change(label(field), '', 'ўзгартирилди' if value else 'олиб ташланди', ui=True)
    if isinstance(field, models.FileField):
        name = getattr(value, 'name', '') or ''
        if name == (before or ''):
            return None
        return change(label(field), '', 'янги файл юкланди' if name else 'олиб ташланди', ui=True)
    if field.is_relation:
        if before == value:
            return None
        return change(label(field), related_name(field, before), related_name(field, value))
    if creating and field.has_default() and value == field.get_default():
        return None
    new_text, ui = shown(field, value)
    return change(label(field), '' if creating else shown(field, before)[0], new_text, ui)


def instance_changes(instance, old, fields):
    changes = [item for item in (field_change(field, instance, old) for field in fields) if item and item['old'] != item['new']]
    if isinstance(instance, Employee) and any(item['field'] == 'Лавозим' for item in changes):
        # Лавозим номи ўзгарган: штат қатори шу номнинг такрори.
        changes = [item for item in changes if item['field'] != 'Штат лавозими']
    return changes


def deleted_changes(instance):
    changes = []
    for field in tracked_fields(instance):
        if field.name in SECRET or isinstance(field, models.FileField):
            continue
        value = getattr(instance, field.attname)
        if field.is_relation:
            changes.append(change(label(field), related_name(field, value), ''))
        elif not (field.has_default() and value == field.get_default()):
            text, ui = shown(field, value)
            changes.append(change(label(field), text, '', ui))
    return changes


# ---- Сигналлар: асосий объектлар ----
def remember_old_values(sender, instance, raw=False, update_fields=None, **kwargs):
    if raw:
        return
    fields = tracked_fields(instance, update_fields)
    if sender is User and '_password' in instance.__dict__ and instance._password is None and not instance._state.adding:
        # Django киришда эски хешни ўзи янгилайди: пароль ўзгармаган (set_password да _password тўлган бўлади).
        fields = [field for field in fields if field.name != 'password']
    old = None
    if fields and instance.pk is not None and not instance._state.adding:
        old = sender._base_manager.filter(pk=instance.pk).values(*(field.attname for field in fields)).first()
    instance._audit = (old, fields)


def object_saved(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    old, fields = instance.__dict__.pop('_audit', (None, ()))
    if not fields or (old is None and not created):
        return
    changes = instance_changes(instance, None if created else old, fields)
    if sender is User:
        track_user(instance, 'create' if created else 'update', changes)
        return
    action = 'create' if created else 'update'
    if sender is Employee:
        changes = merge_changes(absorb_user_entry(instance.user_id), changes)
        if not created and old.get('is_deleted') is False and instance.is_deleted:
            action = 'delete' if not is_dismissed_now(instance) else 'dismiss'
            changes = [item for item in changes if item['field'] != DELETED_LABEL]
    if action == 'update' and not changes:
        return
    track(OBJECT_TYPES[sender], instance.pk, object_name(instance), action, changes)


def is_dismissed_now(employee):
    return EmployeeArchive.objects.filter(employee_id=employee.pk).exists()


def object_deleted(sender, instance, **kwargs):
    context = _context.get()
    if sender is User and context and instance.pk in context.closed_users:
        return
    if sender is Employee and context and instance.user_id:
        context.closed_users.add(instance.user_id)
    try:
        name = object_name(instance)
    except (Department.DoesNotExist, Section.DoesNotExist):   # цехи билан бирга ўчяпти
        name = instance.name
    track(OBJECT_TYPES[sender], instance.pk, name, 'delete', deleted_changes(instance))


# ---- Сигналлар: ходимга тегишли ёзувлар ----
def track_employee(employee_id, action, changes, note=''):
    employee = Employee.objects.filter(pk=employee_id).first()
    if employee is not None:
        track('employee', employee.pk, object_name(employee), action, changes, note)


def track_user(user, action, changes):
    """Ҳисоб ходимга боғланган бўлса — ходимнинг ёзуви, акс ҳолда ҳисобнинг ўзи."""
    if not changes and action == 'update':
        return
    employee = Employee.objects.filter(user_id=user.pk).first()
    if employee is None:
        track('user', user.pk, object_name(user), action, changes)
        return
    # Исм-фамилия ҳисобга ходимдан кўчирилади: ходимнинг ўзида ёзилган.
    changes = [item for item in changes if item['field'] not in ('Исм', 'Фамилия')]
    track('employee', employee.pk, object_name(employee), 'update', changes)


def profile_saved(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    old, fields = instance.__dict__.pop('_audit', (None, ()))
    if not fields or (old is None and not created):
        return
    # Юз тасвири ходимнинг асосий тасвиридан кўчирилади.
    changes = instance_changes(instance, None if created else old, [field for field in fields if field.name != 'face_image'])
    track_user(instance.user, 'update', changes)


def new_value(text, instance, name):
    field = instance._meta.get_field(name)
    return change(text, '', shown(field, getattr(instance, name))[0])


def order_changes(instance):
    return [new_value('Буйруқ рақами', instance, 'order_number'), new_value('Буйруқ санаси', instance, 'order_date')]


def transfer_saved(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        track_employee(instance.employee_id, 'transfer', order_changes(instance))


def archive_saved(sender, instance, created, raw=False, **kwargs):
    if not raw:
        dismissed = new_value('Ишдан бўшатилган сана', instance, 'dismissal_date')
        track_employee(instance.employee_id, 'dismiss', [dismissed, *order_changes(instance)])


def vacation_saved(sender, instance, created, raw=False, update_fields=None, **kwargs):
    if raw:
        return
    if created:
        short = 'Сафар' if instance.leave_type == WORK_STATUS_BUSINESS_TRIP else 'Таътил'
        track_employee(instance.employee_id, instance.leave_type, [
            *order_changes(instance), new_value(f'{short} бошланиши', instance, 'start_date'), new_value(f'{short} тугаши', instance, 'end_date'),
        ])
    elif 'closed_at' in (update_fields or ()) and not instance.employee.is_deleted:   # ишдан бўшаганда амалнинг ўзи ёзилади
        returned = [new_value('Ишга қайтган сана', instance, 'returned_date')] if instance.returned_date else []
        note = '' if returned else 'Муддати тугади' if instance.is_started else 'Бошланмасдан бекор қилинди'
        track_employee(instance.employee_id, f'{instance.leave_type}_end', returned, note)


def rehired(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        track_employee(instance.employee_id, 'rehire', [])


def document_saved(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        track_employee(instance.employee_id, 'update', [change(f'Ҳужжат: {instance.get_kind_display()}', '', instance.original_name)])


def document_deleted(sender, instance, **kwargs):
    track_employee(instance.employee_id, 'update', [change(f'Ҳужжат: {instance.get_kind_display()}', instance.original_name, '')])


def replacement_old(sender, instance, raw=False, **kwargs):
    if not raw:
        previous = EmployeeReplacement.objects.select_related('substitute').filter(pk=instance.pk).first() if instance.pk else None
        instance._audit_substitute = object_name(previous.substitute) if previous else ''


def replacement_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        old = instance.__dict__.pop('_audit_substitute', '')
        track_employee(instance.employee_id, 'update', [change('Ўринбосар', old, object_name(instance.substitute))])


def replacement_deleted(sender, instance, **kwargs):
    substitute = Employee.objects.filter(pk=instance.substitute_id).first()
    track_employee(instance.employee_id, 'update', [change('Ўринбосар', object_name(substitute) if substitute else '—', '')])


def certificate_saved(sender, instance, created, raw=False, **kwargs):
    if not raw and (created or instance.revoked):
        text = 'бекор қилинди' if instance.revoked else 'берилди'
        track_employee(instance.employee_id, 'update', [change('Кириш калити', '', text, ui=True)])


def timekeeper_saved(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        track_employee(instance.employee_id, 'update', [change('Табелчи (цех)', '', instance.department.name)])


def timekeeper_deleted(sender, instance, **kwargs):
    department = Department.objects.filter(pk=instance.department_id).first()
    track_employee(instance.employee_id, 'update', [change('Табелчи (цех)', department.name if department else '—', '')])


def image_changed(sender, instance, created, raw=False, **kwargs):
    """TB расмни ўз фойдаланувчиси номидан алмаштиради (X-Actor-Username): ким экани изоҳда."""
    request = _context.get().request if _context.get() else None
    if created and not raw and instance.changed_by_username and isinstance(getattr(request, 'user', None), ServiceApiUser):
        image = Employee._meta.get_field('base_image').verbose_name
        track_employee(instance.employee_id, 'update', [change(image, '', 'янги файл юкланди', ui=True)],
                       note=f'Расмни алмаштирган: {instance.changed_by_username}')


# ---- Сигналлар: кириш ва чиқиш ----
def logged_in(sender, request, user, **kwargs):
    if not getattr(request, 'audit_skip_login', False):
        record('login', 'user', user.pk, object_name(user), request=request, actor=user_fields(user))


def logged_out(sender, request, user, **kwargs):
    if user is not None:
        record('logout', 'user', user.pk, object_name(user), request=request, actor=user_fields(user))


def login_failed(sender, credentials, request=None, **kwargs):
    """Базада йўқ логин ёзилмайди: логин майдонига адашиб пароль ёзилган бўлиши мумкин."""
    user = User.objects.filter(username=str(credentials.get('username') or '')).first()
    actor = user_fields(user) if user else {}
    record('login_failed', 'user', user.pk if user else None, object_name(user) if user else 'Номаълум логин', request=request, actor=actor)


def bulk_update(model, objects, fields, batch_size=500):
    """model.objects.bulk_update() + ҳар бир объект учун тарих ёзуви (bulk_update сигнал бермайди)."""
    old_rows = {
        row['pk']: row for start in range(0, len(objects), batch_size)
        for row in model.objects.filter(pk__in=[item.pk for item in objects[start:start + batch_size]]).values('pk', *fields)
    }
    model.objects.bulk_update(objects, fields, batch_size=batch_size)
    context = _context.get()
    request = context.request if context else None
    common = {**actor_fields(request), 'note': request_note(request), 'action': 'update', 'object_type': OBJECT_TYPES[model]}
    tracked = [model._meta.get_field(name) for name in fields]
    rows = []
    for item in objects:
        changes = instance_changes(item, old_rows[item.pk], tracked) if item.pk in old_rows else []
        changes = [row for row in changes if row['old'] != row['new']]
        if changes:
            rows.append(AuditLog(**common, object_id=item.pk, object_name=object_name(item)[:500], changes=changes))
    AuditLog.objects.bulk_create(rows, batch_size=batch_size)


def connect():
    """AppConfig.ready() да бир марта чақирилади."""
    for model in OBJECT_TYPES:
        pre_save.connect(remember_old_values, sender=model, dispatch_uid=f'audit_old_{model.__name__}')
        post_save.connect(object_saved, sender=model, dispatch_uid=f'audit_saved_{model.__name__}')
        post_delete.connect(object_deleted, sender=model, dispatch_uid=f'audit_deleted_{model.__name__}')
    pre_save.connect(remember_old_values, sender=UserProfile, dispatch_uid='audit_old_profile')
    pre_save.connect(replacement_old, sender=EmployeeReplacement, dispatch_uid='audit_old_replacement')
    for signal, model, handler in (
        (post_save, UserProfile, profile_saved),
        (post_save, EmployeeTransfer, transfer_saved),
        (post_save, EmployeeArchive, archive_saved),
        (post_save, EmployeePastEmployment, rehired),
        (post_save, EmployeeVacation, vacation_saved),
        (post_save, EmployeeDocument, document_saved),
        (post_delete, EmployeeDocument, document_deleted),
        (post_save, EmployeeReplacement, replacement_saved),
        (post_delete, EmployeeReplacement, replacement_deleted),
        (post_save, EmployeeCertificate, certificate_saved),
        (post_save, Timekeeper, timekeeper_saved),
        (post_delete, Timekeeper, timekeeper_deleted),
        (post_save, EmployeeBaseImageChangeLog, image_changed),
        (user_logged_in, None, logged_in),
        (user_logged_out, None, logged_out),
        (user_login_failed, None, login_failed),
    ):
        signal.connect(handler, sender=model, dispatch_uid=f'audit_{handler.__name__}')
