"""«Меҳнат таътилига чиқариш» (2026-12-30): буйруқ, карточкадаги муддат, қайтариш ва муддати билан ўзи «Фаол» бўлиши."""
from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, RequestFactory

from . import vacations
from .models import AuditLog, Employee, EmployeeReplacement, EmployeeVacation, ROLE_USER, UserProfile
from .orders import order_history
from .test_staff import StaffTestCase

TODAY = date(2026, 12, 30)


@contextmanager
def on(day):
    with patch('employees.vacation_views.timezone.localdate', return_value=day):   # битта timezone модули: ҳамма жойга
        yield


class VacationTestCase(StaffTestCase):
    def setUp(self):
        super().setUp()
        self.employee = self.make_employee('Токарь', self.department, self.section, date_of_employment=date(2020, 1, 15))
        self.substitute = self.make_employee('Токарь', self.department, self.section)
        AuditLog.objects.all().delete()

    def post(self, path, data, day=TODAY, client=None):
        with on(day):
            return (client or self.client).post(f'/api/template/employees/{self.employee.pk}/{path}', data, format='json')

    def grant(self, start='30/12/2026', end='12/01/2027', day=TODAY, client=None, **data):
        return self.post('vacation/', {
            'order_number': ' 55-т ', 'order_date': '29/12/2026', 'start_date': start, 'end_date': end, **data,
        }, day, client)

    def give_back(self, day=TODAY, client=None, **data):
        return self.post('vacation/return/', data, day, client)

    def status(self):
        self.employee.refresh_from_db()
        return self.employee.status_key

    def patch_card(self, day=TODAY, **data):
        with on(day):
            return self.client.patch(f'/api/employees/{self.employee.slug}/', data, format='json')

    def html(self, mode='edit/', user=None, day=TODAY):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(user or self.admin)
        with on(day):
            response = web.get(f'/employees/{self.employee.slug}/{mode}')
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def assertRefused(self, response, text):
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(text, str(response.json()))


class GrantTests(VacationTestCase):
    def test_the_status_changes_and_the_order_is_kept(self):
        response = self.grant()

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.status(), 'vacation')
        record = EmployeeVacation.objects.get()
        self.assertEqual(
            (record.order_number, record.order_date, record.start_date, record.end_date, record.days, record.is_started, record.granted_by_username),
            ('55-т', date(2026, 12, 29), TODAY, date(2027, 1, 12), 14, True, self.admin.username),
        )

    def test_the_card_shows_the_dates_and_the_button_changes(self):
        page = self.html()
        self.assertIn('id="openVacationGrantButton"', page)
        self.assertNotIn('id="VacationBanner"', page)

        self.grant()
        for mode in ('edit/', ''):
            page = self.html(mode)
            self.assertIn('Меҳнат таътилида</p>', page)
            self.assertIn('30/12/2026 — 12/01/2027', page)
            self.assertNotIn('id="openVacationGrantButton"', page)
        page = self.html()
        self.assertIn('id="openVacationReturnButton"', page)
        self.assertLess(page.index('id="openTransferModalButton"'), page.index('id="openVacationReturnButton"'))
        self.assertLess(page.index('id="openVacationReturnButton"'), page.index('id="openDismissModalButton"'))

    def test_the_actions_are_in_the_labor_menu(self):
        page = self.html()
        menu = page[page.index('id="laborMenuList"'):]
        places = [menu.index(f'id="{name}"') for name in (
            'openTransferModalButton', 'openVacationGrantButton', 'openStudyLeaveGrantButton', 'openBusinessTripGrantButton', 'openDismissModalButton', 'openOrderHistoryButton',
        )]
        self.assertEqual(places, sorted(places))
        self.assertEqual(page.count('id="openOrderHistoryButton"'), 1)
        view = self.html('')   # кўриш саҳифасида амаллар йўқ, буйруқлар тарихи алоҳида тугма
        self.assertNotIn('id="laborMenu"', view)
        self.assertIn('id="openOrderHistoryButton"', view)

    def test_wrong_dates_are_refused(self):
        for fields, text in (
            ({'start': '10/01/2027', 'end': '09/01/2027'}, 'Бошланиш санасидан олдин'),
            ({'start': '01/12/2026', 'end': '29/12/2026'}, 'ўтиб кетган'),
            ({'end': '12/01/2062'}, 'бир йилдан узун'),
            ({'start': '01/01/2062', 'end': '12/01/2062'}, 'Йил нотўғри'),
            ({'end': ''}, 'кўринишида'),
            ({'order_number': ' '}, 'Буйруқ рақамини киритинг'),
            ({'order_date': '31/12/2026'}, 'келажакда'),
        ):
            with self.subTest(fields=fields):
                self.assertRefused(self.grant(**fields), text)
        self.assertEqual(self.status(), 'working')
        self.assertFalse(EmployeeVacation.objects.exists())

    def test_not_before_the_hiring_date(self):
        Employee.objects.filter(pk=self.employee.pk).update(date_of_employment=date(2026, 12, 30))
        self.assertRefused(self.grant(start='29/12/2026'), 'Ишга қабул қилинган санадан (30/12/2026)')

    def test_only_one_at_a_time_and_only_for_an_active_employee(self):
        self.grant()
        self.assertRefused(self.grant(), '30/12/2026 — 12/01/2027')
        self.give_back()
        Employee.objects.filter(pk=self.employee.pk).update(is_active=False)
        self.assertRefused(self.grant(), 'Фаол эмас')

    def test_only_admin_and_hr(self):
        user = User.objects.create_user('plain', password='secret123')
        UserProfile.objects.create(user=user, role=ROLE_USER)
        Employee.objects.filter(pk=self.employee.pk).update(user=user)
        self.grant()
        self.assertNotIn('id="VacationBanner"', self.html('', user=user))   # буйруқ маълумоти — фақат администратор ва HR га
        self.client.force_authenticate(user=user)
        self.assertEqual(self.grant().status_code, 403)
        self.assertEqual(self.give_back().status_code, 403)
        self.assertEqual(self.status(), 'vacation')

    def test_a_status_picked_by_hand_can_get_its_order_later(self):
        self.patch_card(work_status='vacation')
        page = self.html()
        self.assertIn('Буйруғи ва санаси киритилмаган', page)
        self.assertIn('id="openVacationReturnButton"', page)
        self.assertIn('id="VacationGrantModal"', page)
        self.assertEqual(self.grant().status_code, 200)
        self.assertIn('30/12/2026 — 12/01/2027', self.html())


class ReturnTests(VacationTestCase):
    def test_the_employee_comes_back_early(self):
        self.grant()
        EmployeeReplacement.objects.create(employee=self.employee, substitute=self.substitute)
        response = self.give_back(date(2027, 1, 5), returned_date='05/01/2027')

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.status(), 'working')
        self.assertFalse(EmployeeReplacement.objects.exists())
        record = EmployeeVacation.objects.get()
        self.assertEqual((record.returned_date, record.closed_by_username), (date(2027, 1, 5), self.admin.username))
        self.assertIn('id="openVacationGrantButton"', self.html())

    def test_the_date_is_checked(self):
        self.grant()
        self.assertRefused(self.give_back(returned_date='29/12/2026'), 'Таътил бошланган санадан (30/12/2026)')
        self.assertRefused(self.give_back(returned_date='31/12/2026'), 'келажакда')
        self.assertEqual(self.status(), 'vacation')

    def test_a_status_without_an_order_and_an_employee_at_work(self):
        self.patch_card(work_status='vacation')
        self.assertEqual(self.give_back().status_code, 200)
        self.assertEqual(self.status(), 'working')
        self.assertRefused(self.give_back(), 'таътилида эмас')

    def test_over_staff_is_given_back(self):
        self.patch_card(work_status='over_staff')
        self.grant()
        self.assertEqual(self.status(), 'vacation')
        self.give_back()
        self.assertEqual(self.status(), 'over_staff')


class ScheduleTests(VacationTestCase):
    def sync(self, day):
        self.assertTrue(vacations.sync_vacations(day))

    def test_active_again_the_day_after_the_last_day(self):
        self.grant()
        EmployeeReplacement.objects.create(employee=self.employee, substitute=self.substitute)
        self.sync(date(2027, 1, 12))
        self.assertEqual(self.status(), 'vacation')   # охирги куни ҳам таътил
        self.sync(date(2027, 1, 13))
        self.assertEqual(self.status(), 'working')
        record = EmployeeVacation.objects.get()
        self.assertIsNotNone(record.closed_at)
        self.assertIsNone(record.returned_date)
        self.assertFalse(EmployeeReplacement.objects.exists())

    def test_a_future_vacation_starts_on_its_day(self):
        response = self.grant(start='10/01/2027', end='20/01/2027')
        self.assertIn('10/01/2027 дан бошланади', response.json()['message'])
        self.assertEqual(self.status(), 'working')
        page = self.html()
        self.assertIn('Меҳнат таътили расмийлаштирилган', page)
        self.assertIn('Меҳнат таътилини бекор қилиш', page)

        self.sync(date(2027, 1, 9))
        self.assertEqual(self.status(), 'working')
        self.sync(date(2027, 1, 10))
        self.assertEqual(self.status(), 'vacation')
        self.sync(date(2027, 1, 21))
        self.assertEqual(self.status(), 'working')

    def test_a_future_vacation_can_be_cancelled(self):
        self.grant(start='10/01/2027', end='20/01/2027')
        self.assertEqual(self.patch_card(work_status='', grade='5').status_code, 200)   # карточкани сақлаш уни бекор қилмайди
        self.assertIsNone(EmployeeVacation.objects.get().closed_at)
        self.give_back()
        self.sync(date(2027, 1, 10))
        self.assertEqual(self.status(), 'working')
        self.assertIn('Бошланмасдан бекор қилинган', self.html())

    def test_nobody_opened_the_site_during_the_whole_vacation(self):
        self.grant(start='01/01/2027', end='03/01/2027')
        self.sync(date(2027, 1, 5))
        record = EmployeeVacation.objects.get()
        self.assertEqual((self.status(), record.is_started, record.closed_at is None), ('working', True, False))

    def test_one_failure_does_not_stop_the_others(self):
        self.grant()
        first, self.employee = self.employee, self.substitute
        self.grant()
        real = vacations.sync_employee

        def broken(employee_id, today):
            if employee_id == min(first.pk, self.employee.pk):
                raise RuntimeError
            real(employee_id, today)

        with patch('employees.vacations.sync_employee', broken), self.assertLogs('employees.vacations', 'ERROR'):
            self.assertFalse(vacations.sync_vacations(date(2027, 2, 1)))
        self.assertEqual(EmployeeVacation.objects.filter(closed_at__isnull=True).count(), 1)

    def test_the_first_request_of_a_day_sees_the_new_status(self):
        self.grant()
        seen = []
        middleware = vacations.VacationMiddleware(lambda request: seen.append(self.status()))
        request = RequestFactory().get('/')
        for day in (date(2027, 1, 12), date(2027, 1, 13)):
            with on(day):
                middleware(request)
        self.assertEqual(seen, ['vacation', 'working'])
        with on(date(2027, 1, 13)), self.assertNumQueries(0):
            vacations.VacationMiddleware.__call__(self.without_response(middleware), request)

    @staticmethod
    def without_response(middleware):
        middleware.get_response = lambda request: None
        return middleware

    def test_a_failure_does_not_break_the_site(self):
        middleware = vacations.VacationMiddleware(lambda request: 'ok')
        request = RequestFactory().get('/')
        with patch('employees.vacations.sync_vacations', side_effect=RuntimeError) as sync, self.assertLogs('employees.vacations', 'ERROR'):
            self.assertEqual([middleware(request), middleware(request)], ['ok', 'ok'])
        self.assertEqual(sync.call_count, 1)   # ҳар сўровда эмас, бир дақиқадан кейин қайта уринади


class OtherWaysTests(VacationTestCase):
    def test_a_status_changed_on_the_card_ends_the_vacation(self):
        for status in ('', 'sick_leave'):
            with self.subTest(status=status):
                self.grant()
                self.patch_card(day=date(2027, 1, 4), work_status=status)
                record = EmployeeVacation.objects.last()
                self.assertEqual((record.returned_date, record.closed_by_username), (date(2027, 1, 4), self.admin.username))
                self.assertEqual(self.status(), status or 'working')

    def test_saving_the_card_during_the_vacation_keeps_it(self):
        self.grant()
        self.patch_card(work_status='vacation', is_active=True, grade='5')
        self.assertIsNone(EmployeeVacation.objects.get().closed_at)

    def test_dismissal_closes_it(self):
        self.grant()
        AuditLog.objects.all().delete()
        self.assertEqual(self.post('dismiss/', {'dismissal_date': '30/12/2026', 'order_number': '9', 'order_date': '30/12/2026'}).status_code, 200)
        record = EmployeeVacation.objects.get()
        self.assertEqual((record.closed_at is None, record.returned_date), (False, None))
        self.assertEqual(AuditLog.objects.get().action, 'dismiss')

    def test_it_is_in_the_order_history(self):
        self.grant()
        self.give_back(returned_date='30/12/2026')
        event = order_history(self.employee)[0]
        self.assertEqual((event['kind'], event['order_number'], event['vacation'].days), ('vacation', '55-т', 14))
        self.assertIn('Меҳнат таътилига чиқарилган', self.html())

    def test_the_public_api_does_not_show_the_order(self):
        self.grant()
        self.assertNotIn('55-т', self.client.get(f'/api/employees/{self.employee.slug}/').content.decode())


class StudyLeaveTests(VacationTestCase):
    """«Ўқув таътилига чиқариш» — меҳнат таътили билан бир хил тартибда, ўз ҳолати билан."""

    def study(self, **fields):
        return self.grant(leave_type='study_leave', **fields)

    def test_the_same_order_with_its_own_status(self):
        response = self.study()
        self.assertEqual((response.status_code, response.json()['message']), (200, 'Ходим ўқув таътилига чиқарилди'))
        self.assertEqual(self.status(), 'study_leave')
        self.assertEqual(AuditLog.objects.get().action, 'study_leave')
        page = self.html()
        self.assertIn('Ўқув таътилида</p>', page)
        self.assertIn('id="openStudyLeaveReturnButton"', page)
        self.assertIn('id="openVacationGrantButton"', page)
        self.assertIn('Ўқув таътилига чиқарилган', page)

        self.assertRefused(self.give_back(), 'меҳнат таътилида эмас')
        self.assertEqual(self.give_back(leave_type='study_leave').status_code, 200)
        self.assertEqual(self.status(), 'working')

    def test_it_ends_by_itself(self):
        self.study()
        vacations.sync_vacations(date(2027, 1, 12))
        self.assertEqual(self.status(), 'study_leave')
        vacations.sync_vacations(date(2027, 1, 13))
        self.assertEqual(self.status(), 'working')
        self.assertEqual(AuditLog.objects.latest('id').action, 'study_leave_end')

    def test_the_days_do_not_overlap_with_the_vacation(self):
        self.grant()
        self.assertRefused(self.study(start='12/01/2027', end='20/01/2027'), 'меҳнат таътилига тўғри келади: 30/12/2026 — 12/01/2027')
        self.assertEqual(self.status(), 'vacation')

    def test_it_may_follow_the_vacation(self):
        self.grant()
        self.assertEqual(self.study(start='13/01/2027', end='20/01/2027').status_code, 200)
        page = self.html()
        self.assertIn('id="VacationBanner"', page)
        self.assertIn('id="StudyLeaveBanner"', page)
        for day, status in ((12, 'vacation'), (13, 'study_leave'), (20, 'study_leave'), (21, 'working')):
            self.assertTrue(vacations.sync_vacations(date(2027, 1, day)))
            self.assertEqual(self.status(), status, day)

    def test_another_leave_picked_on_the_card_ends_the_current_one(self):
        self.grant()
        self.patch_card(work_status='study_leave')
        self.assertIsNotNone(EmployeeVacation.objects.get().closed_at)
        self.assertIn('Буйруғи ва санаси киритилмаган', self.html())

    def test_unknown_type(self):
        self.assertRefused(self.grant(leave_type='sick_leave'), 'leave_type')


class BusinessTripTests(VacationTestCase):
    """«Хизмат сафарига юбориш» — таътил билан бир хил тартибда, лекин муддатидан олдин чақириб олинмайди."""

    def trip(self, **fields):
        return self.grant(leave_type='business_trip', **fields)

    def test_the_order_the_card_and_the_history(self):
        response = self.trip()
        self.assertEqual((response.status_code, response.json()['message']), (200, 'Ходим хизмат сафарига юборилди'))
        self.assertEqual(self.status(), 'business_trip')
        entry = AuditLog.objects.get()
        self.assertEqual(entry.action, 'business_trip')
        self.assertIn('Сафар бошланиши', str(entry.changes))
        page = self.html()
        self.assertIn('Хизмат сафарида</p>', page)
        self.assertIn('30/12/2026 — 12/01/2027', page)
        self.assertIn('Хизмат сафарига юборилган', page)

    def test_there_is_no_recall(self):
        self.trip()
        page = self.html()
        for name in ('openBusinessTripReturnButton', 'openBusinessTripGrantButton', 'BusinessTripReturnModal'):
            self.assertNotIn(f'id="{name}"', page)
        self.assertRefused(self.give_back(leave_type='business_trip'), 'муддатидан олдин қайтарилмайди')
        self.assertEqual(self.status(), 'business_trip')

    def test_it_ends_by_itself(self):
        EmployeeReplacement.objects.create(employee=self.employee, substitute=self.substitute)
        self.trip()
        vacations.sync_vacations(date(2027, 1, 12))
        self.assertEqual(self.status(), 'business_trip')
        vacations.sync_vacations(date(2027, 1, 13))
        self.assertEqual(self.status(), 'working')
        self.assertFalse(EmployeeReplacement.objects.exists())
        self.assertEqual(AuditLog.objects.latest('id').action, 'business_trip_end')

    def test_a_planned_trip_can_be_cancelled(self):
        self.assertIn('Хизмат сафари расмийлаштирилди: 10/01/2027', self.trip(start='10/01/2027').json()['message'])
        self.assertIn('Хизмат сафарини бекор қилиш', self.html())
        self.assertEqual(self.give_back(leave_type='business_trip').json()['message'], 'Хизмат сафари бекор қилинди')
        self.assertIn('id="openBusinessTripGrantButton"', self.html())

    def test_a_trip_picked_by_hand_can_get_its_order(self):
        self.patch_card(work_status='business_trip')
        page = self.html()
        self.assertIn('id="openBusinessTripGrantButton"', page)
        self.assertNotIn('id="openBusinessTripReturnButton"', page)
        self.assertEqual(self.trip().status_code, 200)
        self.assertEqual(self.status(), 'business_trip')

    def test_the_days_do_not_overlap_with_a_leave(self):
        self.trip()
        self.assertRefused(self.grant(start='12/01/2027', end='20/01/2027'), 'хизмат сафарига тўғри келади: 30/12/2026 — 12/01/2027')


class ListBadgeTests(VacationTestCase):
    def rows(self):
        with on(TODAY):
            data = self.client.get('/api/template/employees/').json()['data']
        return {row['id']: (row['work_status'], row['leave_end_date']) for row in data}

    def test_the_list_knows_the_last_day(self):
        self.grant()
        self.assertEqual(self.rows(), {self.employee.pk: ('vacation', '12/01/2027'), self.substitute.pk: (None, '')})
        self.give_back()
        self.grant(start='10/01/2027', end='20/01/2027')   # ҳали бошланмаган: рўйхатда белги йўқ
        self.assertEqual(self.rows()[self.employee.pk], (None, ''))

    def test_every_leave_type_has_a_badge(self):
        web = Client(HTTP_HOST='192.168.101.6')
        web.force_login(self.admin)
        page = web.get('/employees/').content.decode()
        badges = page[page.index('const LEAVE_BADGES'):page.index('function leaveBadge')]
        for leave_type, texts in vacations.LEAVE_TYPES.items():
            self.assertIn(f'{leave_type}: {{', badges)
            self.assertIn(f"label: '{texts['name']}да'", badges)
            self.assertIn(texts['icon'], badges)

    def test_other_systems_do_not_get_it(self):
        self.grant()
        self.assertNotIn('leave_end_date', self.client.get(f'/api/employees/{self.employee.slug}/').json())


class AuditTests(VacationTestCase):
    def entries(self):
        return [(entry.action, entry.role, {item['field']: (item['old'], item['new']) for item in entry.changes}, entry.note)
                for entry in AuditLog.objects.order_by('id')]

    def test_every_step_is_one_entry(self):
        self.grant()
        self.give_back(returned_date='30/12/2026')
        self.assertEqual(self.entries(), [
            ('vacation', 'admin', {
                'Буйруқ рақами': ('', '55-т'), 'Буйруқ санаси': ('', '29/12/2026'), 'Таътил бошланиши': ('', '30/12/2026'),
                'Таътил тугаши': ('', '12/01/2027'), 'Иш ҳолати': ('', 'Меҳнат таътилида'),
            }, ''),
            ('vacation_end', 'admin', {'Ишга қайтган сана': ('', '30/12/2026'), 'Иш ҳолати': ('Меҳнат таътилида', '')}, ''),
        ])

    def test_the_automatic_end_is_written_by_the_server(self):
        self.grant()
        AuditLog.objects.all().delete()
        vacations.sync_vacations(date(2027, 1, 13))
        self.assertEqual(self.entries(), [('vacation_end', 'system', {'Иш ҳолати': ('Меҳнат таътилида', '')}, 'Муддати тугади')])
