import json
from urllib.parse import urlsplit, urlunsplit

import requests

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from rest_framework.response import Response

from .audit_views import STAFF_ROLES, audit_users
from .bnpzid import build_bnpzid_redirect, get_bnpzid_authorize_request
from .dashboard_stats import build_dashboard_charts
from .document_views import employee_documents_payload
from .import_template import IMPORT_COLUMNS
from .latin import LANG_LATIN, add_override, employee_overrides, request_lang
from .latin_import import AUTOMATIC_HEADERS as LATIN_AUTOMATIC_HEADERS, LATIN_FIELDS, TABEL_HEADER as LATIN_TABEL_HEADER
from .template_views import EmployeeImportExcelTemplateView
from .models import AUDIT_ACTION_CHOICES, AUDIT_OBJECT_CHOICES, AUDIT_ROLE_CHOICES, Department, EMPLOYEE_STATUS_CHOICES, Employee, EmployeeArchive, EmployeeCategory, PositionCategory, Section, ROLE_ADMIN, ROLE_CHOICES, ROLE_HR, StaffPosition, UserProfile, WorkSchedule
from .ordering import order_sections_by_code
from .orders import order_history, order_history_overrides
from .permissions import is_admin, is_admin_or_hr
from .security import (
    PENDING_FACE_AUTH_ATTEMPTS,
    PENDING_FACE_AUTH_STARTED_AT,
    client_ip,
    is_login_locked,
    register_login_failure,
    reset_login_failures,
    start_pending_face_auth,
)
from .sections_tree import annotate_path_labels, order_depth_first
from .staff import current_staff_position_id, employee_rate, is_apprentice_section_name, is_no_staff_section_name, plain_number, staff_position_latin
from .vacations import vacation_state


PENDING_FACE_AUTH_USER_ID = 'pending_face_auth_user_id'
PENDING_FACE_AUTH_BACKEND = 'pending_face_auth_backend'
PENDING_FACE_AUTH_NEXT = 'pending_face_auth_next'
PENDING_BNPZID_REQUEST = 'pending_bnpzid_request'


def get_section_choices():
    """Отделы для выпадающих списков: «родитель, затем вложенные», с путём «Юридик хизмати / Юридик бўлим»."""
    ordered = order_depth_first(order_sections_by_code(Section.objects.select_related('department')))
    return annotate_path_labels(ordered)


def latin_page_overrides(request, employee):
    """Сервер чизадиган ходим саҳифалари учун: лотин тилида ходимнинг лотинча қийматлари (base.html → latin.js)."""
    if request_lang(request) != LANG_LATIN:
        return {}
    return order_history_overrides(employee, employee_overrides(employee))


def get_employee_web_queryset():
    return Employee.objects.select_related('department', 'section', 'section__department', 'position_category', 'employee_category', 'work_schedule').filter(is_deleted=False)


def get_safe_redirect_url(request, fallback_url):
    next_url = request.GET.get('next') or request.POST.get('next')
    if next_url and url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
        return next_url
    return fallback_url


def clear_pending_face_auth(session):
    for key in (
        PENDING_FACE_AUTH_USER_ID, PENDING_FACE_AUTH_BACKEND, PENDING_FACE_AUTH_NEXT, PENDING_BNPZID_REQUEST,
        PENDING_FACE_AUTH_STARTED_AT, PENDING_FACE_AUTH_ATTEMPTS,
    ):
        session.pop(key, None)


def get_bnpzid_access_check_url(redirect_uri):
    parts = urlsplit(str(redirect_uri or '').strip())
    if not parts.scheme or not parts.netloc:
        return ''
    return urlunsplit((parts.scheme, parts.netloc, '/api/v1/users/bnpzid/access-check/', '', ''))


def resolve_bnpzid_access_check_url(client_config, redirect_uri):
    configured_url = str((client_config or {}).get('access_check_url', '')).strip()
    if configured_url:
        parts = urlsplit(configured_url)
        if parts.scheme and parts.netloc:
            return configured_url
    return get_bnpzid_access_check_url(redirect_uri)


def get_bnpzid_access_check_verify_value():
    ca_bundle = str(getattr(settings, 'BNPZID_ACCESS_CHECK_CA_BUNDLE', '') or '').strip()
    if ca_bundle:
        return ca_bundle
    return bool(getattr(settings, 'BNPZID_ACCESS_CHECK_VERIFY_SSL', True))


def resolve_bnpzid_client_access(user, bnpzid_request):
    from .bnpzid import get_bnpzid_client_config as _get_client_config
    client_id = str((bnpzid_request or {}).get('client_id', '')).strip()
    redirect_uri = str((bnpzid_request or {}).get('redirect_uri', '')).strip()
    client_config = _get_client_config(client_id) or {}
    client_secret = str(client_config.get('client_secret', '')).strip()
    access_check_url = resolve_bnpzid_access_check_url(client_config, redirect_uri)
    employee = getattr(user, 'employee', None)

    if not client_id or not client_secret:
        raise ValueError('bnpzID мижозининг конфигурацияси нотўғри.')

    if not access_check_url:
        return {'allowed': True, 'requires_face_id': False, 'error': ''}

    try:
        response = requests.post(
            access_check_url,
            json={
                'client_id': client_id,
                'client_secret': client_secret,
                'username': user.username,
                'employee_slug': getattr(employee, 'slug', '') or '',
                'tabel_number': getattr(employee, 'tabel_number', '') or '',
            },
            timeout=10,
            verify=get_bnpzid_access_check_verify_value(),
        )
    except requests.RequestException as exc:
        raise ValueError(f'bnpzID мижозининг рухсатини текшириб бўлмади: {exc}') from exc

    try:
        payload = response.json()
    except ValueError:
        payload = {}

    if response.status_code == 403:
        return {
            'allowed': False,
            'requires_face_id': False,
            'error': payload.get('error') or 'Сизга ушбу тизимга кириш рухсат этилмаган.',
        }

    if response.status_code >= 400:
        raise ValueError(payload.get('error') or f'bnpzID мижози рухсатини текширишда хато (HTTP {response.status_code}).')

    return {
        'allowed': bool(payload.get('allowed', False)),
        'requires_face_id': bool(payload.get('face_id_required', False)),
        'error': payload.get('error') or '',
    }


def start_bnpzid_authorization(request, *, user, profile, bnpzid_request, fresh_login=False):
    """fresh_login=True — фойдаланувчи ҳозиргина пароль киритди (ҳали тизимга кирмаган).

    Бу ҳолда профилда «Face ID орқали кириш» ёқилган бўлса (администратор, HR), bnpzID мижози Face ID
    талаб қилмаса ҳам юз текширилади: акс ҳолда bnpzID ҳаволаси орқали Face ID четлаб ўтилар эди.
    """
    try:
        access = resolve_bnpzid_client_access(user, bnpzid_request)
    except ValueError as exc:
        clear_pending_face_auth(request.session)
        return None, str(exc)

    if not access.get('allowed'):
        clear_pending_face_auth(request.session)
        return None, access.get('error') or 'Сизга ушбу тизимга кириш рухсат этилмаган.'

    requires_face_id = bool(access.get('requires_face_id')) or bool(
        fresh_login and profile is not None and profile.requires_face_id_login
    )
    if requires_face_id:
        if profile is None or not profile.avatar_image:
            clear_pending_face_auth(request.session)
            return None, 'Ушбу фойдаланувчи учун Face ID созланмаган. Ходим карточкасида асосий тасвирни юкланг.'

        request.session[PENDING_FACE_AUTH_USER_ID] = user.id
        request.session[PENDING_FACE_AUTH_BACKEND] = getattr(user, 'backend', 'django.contrib.auth.backends.ModelBackend')
        request.session[PENDING_FACE_AUTH_NEXT] = ''
        request.session[PENDING_BNPZID_REQUEST] = {
            'client_id': bnpzid_request['client_id'],
            'redirect_uri': bnpzid_request['redirect_uri'],
            'state': bnpzid_request.get('state', ''),
        }
        start_pending_face_auth(request.session)
        request.session.modified = True
        return 'face_required', ''

    clear_pending_face_auth(request.session)
    # Тизимда турган фойдаланувчи бошқа тизимга ўтяпти: бу янги кириш эмас, «Амаллар тарихи» га ёзилмайди.
    request.audit_skip_login = not fresh_login
    login(request, user)
    return build_bnpzid_redirect(
        user=user,
        profile=profile,
        client_id=bnpzid_request['client_id'],
        redirect_uri=bnpzid_request['redirect_uri'],
        state=bnpzid_request['state'],
    ), ''


class AuthenticatedTemplateView(APIView):
    permission_classes = [IsAuthenticated]

    def dispatch(self, request, *args, **kwargs):
        if not getattr(request, 'user', None) or not request.user.is_authenticated:
            login_url = reverse('login')
            redirect_target = f'{login_url}?next={request.get_full_path()}'
            return HttpResponseRedirect(redirect_target)
        return super().dispatch(request, *args, **kwargs)


class LoginPageView(View):
    template_name = 'login.html'

    def _render_login(self, request, *, error_message='', username='', bnpzid_request=None):
        pending_user_id = request.session.get(PENDING_FACE_AUTH_USER_ID)
        pending_bnpzid_request = request.session.get(PENDING_BNPZID_REQUEST)
        if pending_user_id and (not request.user.is_authenticated or pending_bnpzid_request):
            profile = UserProfile.objects.select_related('user').filter(user_id=pending_user_id).first()
            requires_face_auth = profile is not None and profile.avatar_image and (bool(pending_bnpzid_request) or profile.requires_face_id_login)
            if requires_face_auth:
                return render(request, self.template_name, {
                    'face_auth_required': True,
                    'next_url': request.session.get(PENDING_FACE_AUTH_NEXT, ''),
                    'pending_username': profile.user.username,
                    'pending_role_display': profile.get_role_display(),
                    'error_message': error_message,
                })
            clear_pending_face_auth(request.session)

        return render(request, self.template_name, {
            'next_url': request.GET.get('next', '') or request.POST.get('next', ''),
            'error_message': error_message,
            'username': username,
            'bnpzid_request': bnpzid_request,
        })

    def get(self, request, *args, **kwargs):
        bnpzid_request, bnpzid_error = get_bnpzid_authorize_request(request.GET)
        if request.user.is_authenticated and bnpzid_request is not None:
            profile = getattr(request.user, 'profile', None)
            redirect_target, error_message = start_bnpzid_authorization(request, user=request.user, profile=profile, bnpzid_request=bnpzid_request)
            if error_message:
                return self._render_login(request, error_message=error_message, bnpzid_request=bnpzid_request)
            if redirect_target == 'face_required':
                return self._render_login(request, bnpzid_request=bnpzid_request)
            return HttpResponseRedirect(redirect_target)
        if request.user.is_authenticated:
            return HttpResponseRedirect(get_safe_redirect_url(request, settings.LOGIN_REDIRECT_URL))
        if request.GET.get('reset'):
            clear_pending_face_auth(request.session)
        return self._render_login(request, error_message=bnpzid_error, bnpzid_request=bnpzid_request)

    def post(self, request, *args, **kwargs):
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        bnpzid_request, bnpzid_error = get_bnpzid_authorize_request(request.POST)

        if bnpzid_error:
            clear_pending_face_auth(request.session)
            return self._render_login(request, error_message=bnpzid_error, username=username)

        ip = client_ip(request)
        if is_login_locked(username, ip):
            # Пароль текширилмайди ҳам: бу вақтда тўғри пароль ҳам кирита олмайди, танлаб топиш маъносиз.
            clear_pending_face_auth(request.session)
            return self._render_login(
                request,
                error_message='Жуда кўп нотўғри уриниш. 15 дақиқадан сўнг қайта уриниб кўринг.',
                username=username,
                bnpzid_request=bnpzid_request,
            )

        user = authenticate(request, username=username, password=password)

        if user is None:
            register_login_failure(username, ip)
            clear_pending_face_auth(request.session)
            return self._render_login(request, error_message='Логин ёки парол нотўғри.', username=username, bnpzid_request=bnpzid_request)

        reset_login_failures(username, ip)

        profile = getattr(user, 'profile', None)
        redirect_url = get_safe_redirect_url(request, settings.LOGIN_REDIRECT_URL)

        if bnpzid_request is not None:
            redirect_target, error_message = start_bnpzid_authorization(
                request, user=user, profile=profile, bnpzid_request=bnpzid_request, fresh_login=True,
            )
            if error_message:
                return self._render_login(request, error_message=error_message, username=username, bnpzid_request=bnpzid_request)
            if redirect_target == 'face_required':
                return self._render_login(request, bnpzid_request=bnpzid_request)
            return HttpResponseRedirect(redirect_target)

        if profile is not None and profile.requires_face_id_login:
            if not profile.avatar_image:
                clear_pending_face_auth(request.session)
                return self._render_login(
                    request,
                    error_message='Ушбу фойдаланувчи учун Face ID созланмаган. Ходим карточкасида асосий тасвирни юкланг.',
                    username=username,
                    bnpzid_request=bnpzid_request,
                )

            request.session[PENDING_FACE_AUTH_USER_ID] = user.id
            request.session[PENDING_FACE_AUTH_BACKEND] = getattr(user, 'backend', 'django.contrib.auth.backends.ModelBackend')
            request.session[PENDING_FACE_AUTH_NEXT] = redirect_url
            start_pending_face_auth(request.session)
            request.session.modified = True
            return self._render_login(request, bnpzid_request=bnpzid_request)

        clear_pending_face_auth(request.session)
        login(request, user)
        return HttpResponseRedirect(redirect_url)


class LogoutPageView(View):
    def post(self, request, *args, **kwargs):
        logout(request)
        return HttpResponseRedirect(settings.LOGOUT_REDIRECT_URL)

    def get(self, request, *args, **kwargs):
        logout(request)
        return HttpResponseRedirect(settings.LOGOUT_REDIRECT_URL)


def redirect_unless_admin_or_hr(request):
    """Цех/бўлим, ходим қўшиш ва ўчириш саҳифалари — фақат администратор ва HR учун.

    Олдин бу саҳифалар ҳар қандай кирган фойдаланувчига очилар эди (масалан, ўчириш саҳифаси
    бошқа ходимнинг маълумотларини кўрсатарди).
    """
    if is_admin_or_hr(request.user):
        return None
    employee = getattr(request.user, 'employee', None)
    if employee is not None and not employee.is_deleted:
        return HttpResponseRedirect(f'/employees/{employee.slug}/')
    return HttpResponseRedirect('/profile/edit/')


def redirect_plain_user_to_own_card(request):
    """Обычный пользователь (роль «user») видит только свою карточку: список и главная его туда перенаправляют."""
    profile = getattr(request.user, 'profile', None)
    if profile and profile.role == 'user':
        employee = getattr(request.user, 'employee', None)
        if employee and not employee.is_deleted:
            return HttpResponseRedirect(f'/employees/{employee.slug}/')
    return None


class EmployeesListView(AuthenticatedTemplateView):
    """«Ходимлар рўйхати» — список сотрудников (раньше он был на главной странице)."""
    template_name = 'employees_list.html'

    def get(self, request, *args, **kwargs):
        own_card_redirect = redirect_plain_user_to_own_card(request)
        if own_card_redirect is not None:
            return own_card_redirect
        # Импорт ойнасидаги устунлар жадвали шаблон файл билан бир манбадан (import_template.IMPORT_COLUMNS);
        # «Табель рақами» сарлавҳасининг ёзувлари — импортчидан (браузер сарлавҳа қаторини шу бўйича топади).
        tabel_headers = sorted(
            key for key, field in EmployeeImportExcelTemplateView.header_aliases.items() if field == 'tabel_number'
        )
        return render(request, self.template_name, {
            'import_columns': IMPORT_COLUMNS,
            'import_tabel_headers': tabel_headers,
            # «Excelдан тўлиқ импорт» (лотинча ёзув) ойнасидаги устунлар — latin_import.LATIN_FIELDS дан.
            'latin_fields': LATIN_FIELDS,
            'latin_tabel_header': LATIN_TABEL_HEADER,
            'latin_automatic_headers': LATIN_AUTOMATIC_HEADERS,
        })


class DashboardView(AuthenticatedTemplateView):
    template_name = 'dashboard.html'

    def get(self, request, *args, **kwargs):
        own_card_redirect = redirect_plain_user_to_own_card(request)
        if own_card_redirect is not None:
            return own_card_redirect

        if request.headers.get('Accept') == 'application/json':
            return Response({
                'success': True,
                'message': 'Бошқарув панели маълумотлари муваффақиятли олинди',
                'data': self.get_dashboard_data()
            })
        
        charts = build_dashboard_charts(include_staff=is_admin_or_hr(request.user))
        by_key = {chart['key']: chart for chart in charts}
        return render(request, self.template_name, {
            'stats': self.get_dashboard_data(),
            # Қаторлар: штат/ёш/жинс; ҳолат (чапда) ва иш тартиби (ўнгда); лавозим тоифаси ва ходимлар тоифаси (50% / 50%).
            'charts': [by_key[key] for key in ('staff', 'age', 'gender') if key in by_key],
            'status_row': [by_key[key] for key in ('status', 'work_schedule')],
            'category_row': [by_key[key] for key in ('position_category', 'employee_category')],
            'all_charts': charts,
        })

    def get_dashboard_data(self):
        total_employees = Employee.objects.filter(is_deleted=False).count()
        active_employees = Employee.objects.filter(is_deleted=False, is_active=True).count()
        total_departments = Department.objects.count()
        total_sections = Section.objects.count()
        
        return {
            'total_employees': total_employees,
            'active_employees': active_employees,
            'total_departments': total_departments,
            'total_sections': total_sections,
            'inactive_employees': total_employees - active_employees
        }


class DepartmentsWebView(AuthenticatedTemplateView):
    template_name = 'departments.html'
    
    def get(self, request, *args, **kwargs):
        denied = redirect_unless_admin_or_hr(request)
        if denied is not None:
            return denied
        return render(request, self.template_name)


class SectionsWebView(AuthenticatedTemplateView):
    # Тот же шаблон, что и у «Цехлар», но в режиме «только отделы»: таблицы цехов нет.
    template_name = 'departments.html'

    def get(self, request, *args, **kwargs):
        denied = redirect_unless_admin_or_hr(request)
        if denied is not None:
            return denied
        return render(request, self.template_name, {'page_mode': 'sections'})


class StaffWebView(AuthenticatedTemplateView):
    template_name = 'staff.html'

    def get(self, request, *args, **kwargs):
        if not is_admin_or_hr(request.user):
            return HttpResponseRedirect('/')
        return render(request, self.template_name)


def staff_position_prefill(raw_id):
    """«Штат» саҳифасидаги «Янги ходим» тугмаси (?staff_position=<id>): шу штат лавозимининг цехи, бўлими ва номи.

    Ходим қўшиш саҳифасида шулар (цех раҳбари — цехдан) тўлдирилган туради; сақланганда ходим шу қаторга
    бириктирилади (EmployeeSerializer.staff_position_id). Номаълум ёки нотўғри id — оддий бўш саҳифа.
    """
    raw_id = str(raw_id or '').strip()
    if not raw_id.isdigit():
        return None
    position = StaffPosition.objects.select_related('section').filter(pk=int(raw_id)).first()
    if position is None or (position.section_id and is_no_staff_section_name(position.section.name)):
        return None
    return {
        'staff_position_id': position.pk,
        'department_id': position.department_id,
        'section_id': position.section_id,
        'position': position.name,
        'position_latin': staff_position_latin(position),
    }


class EmployeeCreateWebView(AuthenticatedTemplateView):
    template_name = 'employee_create.html'

    def get(self, request, *args, **kwargs):
        denied = redirect_unless_admin_or_hr(request)
        if denied is not None:
            return denied
        return render(request, self.template_name, {
            'staff_prefill': staff_position_prefill(request.GET.get('staff_position')),
            'employee_documents': employee_documents_payload(),
            # Лотин тилида юқорида лотинча исм, фамилия, отасининг исми ва лавозим; кириллчаси (мажбурий) пастки картада.
            'latin_edit': request_lang(request) == LANG_LATIN,
            'departments': Department.objects.order_by('sort_order', 'name'),
            'sections': get_section_choices(),
            'work_schedules': WorkSchedule.objects.all(),
            'position_categories': PositionCategory.objects.all(),
            'employee_categories': EmployeeCategory.objects.all(),
        })


class EmployeeDetailWebView(AuthenticatedTemplateView):
    template_name = 'employee_detail.html'

    def get(self, request, slug, *args, **kwargs):
        employee = get_object_or_404(get_employee_web_queryset(), slug=slug)
        profile = getattr(request.user, 'profile', None)
        user_employee = getattr(request.user, 'employee', None)
        can_edit_sizes_only = bool(
            profile is not None
            and profile.role == 'user'
            and user_employee is not None
            and user_employee.pk == employee.pk
        )

        if profile is not None and profile.role == 'user' and not can_edit_sizes_only:
            if user_employee is not None and not user_employee.is_deleted:
                return HttpResponseRedirect(f'/employees/{user_employee.slug}/')
            return HttpResponseRedirect('/')
        if not is_admin_or_hr(request.user) and (user_employee is None or user_employee.pk != employee.pk):
            return redirect_unless_admin_or_hr(request)   # профили йўқ фойдаланувчи ҳам фақат ўз карточкасини кўради

        return render(request, self.template_name, {
            'employee': employee,
            'latin_page_overrides': latin_page_overrides(request, employee),
            'page_mode': 'view',
            # Паспорт ва дипломлар — фақат администратор ва HR га (оддий ходимнинг ўз карточкасида ҳам йўқ).
            'employee_documents': employee_documents_payload(employee) if is_admin_or_hr(request.user) else None,
            'order_history': order_history(employee) if is_admin_or_hr(request.user) else None,
            'vacation': vacation_state(employee) if is_admin_or_hr(request.user) else None,
            'status_choices': EMPLOYEE_STATUS_CHOICES,
            'work_schedules': WorkSchedule.objects.all(),
            'position_categories': PositionCategory.objects.all(),
            'employee_categories': EmployeeCategory.objects.all(),
            'can_edit_sizes_only': can_edit_sizes_only,
            'departments': Department.objects.order_by('sort_order', 'name'),
            'sections': get_section_choices(),
        })


# Давр филтри (partials/period_filter.html): (майдон id си, ёрлиғи).
PERIOD_FIELDS = (('dateFromFilter', 'Санадан'), ('dateToFilter', 'Санагача'))


class ReportWebView(AuthenticatedTemplateView):
    """«Ҳисобот»: ишдан бўшатилган (сукут) ва ишлаётган ходимлар, филтрлар ва давр билан (фақат администратор ва HR)."""

    def get(self, request, *args, **kwargs):
        denied = redirect_unless_admin_or_hr(request)
        return denied if denied is not None else render(request, 'report.html', {'period_fields': PERIOD_FIELDS})


class AuditLogWebView(AuthenticatedTemplateView):
    """«Амаллар тарихи»: тизимда ким нима қилгани (фақат администратор)."""

    def get(self, request, *args, **kwargs):
        if not is_admin(request.user):
            return redirect_unless_admin_or_hr(request) or HttpResponseRedirect('/')
        return render(request, 'audit.html', {
            'period_fields': PERIOD_FIELDS,
            'role_choices': [(STAFF_ROLES, 'Администратор ва HR'), *AUDIT_ROLE_CHOICES],
            'action_choices': AUDIT_ACTION_CHOICES,
            'object_choices': AUDIT_OBJECT_CHOICES,
            'users': audit_users(),
        })


NO_WORKPLACE = {'staff_position_id': None, 'department_id': None, 'section_id': None, 'staff_rate': 1}


class ArchivedEmployeeWebView(AuthenticatedTemplateView):
    """Архивдаги ходимнинг тўлиқ карточкаси: ўша кўриш саҳифаси, таҳрирлашсиз; «Қайта ишга қабул қилиш» тугмаси билан."""

    def get(self, request, slug, *args, **kwargs):
        denied = redirect_unless_admin_or_hr(request)
        if denied is not None:
            return denied
        record = get_object_or_404(
            EmployeeArchive.objects.select_related(
                'employee__department', 'employee__section__department', 'employee__position_category',
                'employee__employee_category', 'employee__work_schedule', 'employee__user',
            ),
            employee__slug=slug, employee__is_deleted=True,
        )
        overrides = latin_page_overrides(request, record.employee)
        if request_lang(request) == LANG_LATIN:
            add_override(overrides, record.department_name, record.department_name_latin)
            add_override(overrides, record.section_name, record.section_name_latin)
        return render(request, 'employee_detail.html', {
            'employee': record.employee,
            'archive_record': record,
            # «Қайта ишга қабул қилиш» ойнаси: лавозим рўйхати учун ходимнинг иш жойи йўқ деб олинади.
            'employee_position': {**employee_position_payload(record.employee), **NO_WORKPLACE},
            'rehire_latin_edit': request_lang(request) == LANG_LATIN,
            'latin_page_overrides': overrides,
            'page_mode': 'view',
            'employee_documents': employee_documents_payload(record.employee),
            'order_history': order_history(record.employee, record),
            'status_choices': EMPLOYEE_STATUS_CHOICES,
            'work_schedules': WorkSchedule.objects.all(),
            'position_categories': PositionCategory.objects.all(),
            'employee_categories': EmployeeCategory.objects.all(),
            'can_edit_sizes_only': False,
            'departments': Department.objects.order_by('sort_order', 'name'),
            'sections': get_section_choices(),
        })


class EmployeeEditWebView(AuthenticatedTemplateView):
    template_name = 'employee_detail.html'

    def get(self, request, slug, *args, **kwargs):
        employee = get_object_or_404(get_employee_web_queryset(), slug=slug)
        profile = getattr(request.user, 'profile', None)
        user_employee = getattr(request.user, 'employee', None)

        if profile is not None and profile.role == 'user':
            if user_employee is not None and user_employee.pk == employee.pk and not user_employee.is_deleted:
                return HttpResponseRedirect(f'/employees/{employee.slug}/')
            if user_employee is not None and not user_employee.is_deleted:
                return HttpResponseRedirect(f'/employees/{user_employee.slug}/')
            return HttpResponseRedirect('/')
        denied = redirect_unless_admin_or_hr(request)
        if denied is not None:
            return denied

        return render(request, self.template_name, {
            'employee': employee,
            'latin_page_overrides': latin_page_overrides(request, employee),
            # Лотин тилида юқоридаги исм, фамилия, отасининг исми ва лавозим — лотинча қийматлар; кириллчаси пастки картада.
            'latin_edit': request_lang(request) == LANG_LATIN,
            'page_mode': 'edit',
            'employee_position': employee_position_payload(employee),
            'employee_documents': employee_documents_payload(employee),
            'order_history': order_history(employee),
            'vacation': vacation_state(employee),
            'status_choices': EMPLOYEE_STATUS_CHOICES,
            'work_schedules': WorkSchedule.objects.all(),
            'position_categories': PositionCategory.objects.all(),
            'employee_categories': EmployeeCategory.objects.all(),
            'can_edit_sizes_only': False,
            'departments': Department.objects.order_by('sort_order', 'name'),
            'sections': get_section_choices(),
        })


def employee_position_payload(employee):
    """«Бошқа ишга ўтказиш» ойнасидаги лавозим рўйхати учун: ходимнинг ҳозирги штатдаги ўрни ва улуши."""
    sections = list(Section.objects.order_by('pk').values_list('pk', 'name'))
    return {
        'staff_position_id': current_staff_position_id(employee),
        'department_id': employee.department_id,
        'section_id': employee.section_id,
        'staff_rate': plain_number(employee_rate(employee)),   # неча штатда ишлайди: бўш жой шунга етиши керак
        # Штат ажратилмайдиган бўлимлар («Шогиртлар», «Св.шт.»): уларда рўйхат йўқ, лавозим қўлда ёзилади.
        'no_staff_section_ids': [pk for pk, name in sections if is_no_staff_section_name(name)],
        # Улардан «Шогиртлар»: лавозим цех штатидан танланади ва ёнига «шогирди» ёзилади.
        'apprentice_section_ids': [pk for pk, name in sections if is_apprentice_section_name(name)],
    }


class EmployeeDeleteWebView(AuthenticatedTemplateView):
    template_name = 'employee_delete.html'

    def get(self, request, slug, *args, **kwargs):
        denied = redirect_unless_admin_or_hr(request)
        if denied is not None:
            return denied
        employee = get_object_or_404(get_employee_web_queryset(), slug=slug)
        return render(request, self.template_name, {
            'employee': employee,
            'latin_page_overrides': latin_page_overrides(request, employee),
        })


class UsersWebView(AuthenticatedTemplateView):
    template_name = 'users.html'

    def get(self, request, *args, **kwargs):
        profile = getattr(request.user, 'profile', None)
        if profile is None or profile.role not in {ROLE_ADMIN, ROLE_HR}:
            return HttpResponseRedirect('/')
        return render(request, self.template_name, {
            'role_choices': ROLE_CHOICES,
        })


class UserAccessWebView(AuthenticatedTemplateView):
    template_name = 'user_access.html'

    def get(self, request, *args, **kwargs):
        profile = getattr(request.user, 'profile', None)
        if profile is None or profile.role != ROLE_ADMIN:
            return HttpResponseRedirect('/')
        return render(request, self.template_name, {
            'role_choices': ROLE_CHOICES,
        })


class ProfileEditWebView(AuthenticatedTemplateView):
    template_name = 'profile_edit.html'

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name, {
            'employee': getattr(request.user, 'employee', None),
        })
