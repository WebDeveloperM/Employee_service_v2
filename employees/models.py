import re
from decimal import Decimal

from django.db import models, transaction
from django.contrib.auth.models import User, Group
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.template.defaultfilters import slugify

from .document_storage import PrivateDocumentStorage, employee_document_path


# Ходим разряди: 1–2 хонали рақам ва охирида ихтиёрий «*» (4, 12, 12*).
GRADE_RE = re.compile(r'(\d{1,2})(\*?)')

ROLE_ADMIN = 'admin'
ROLE_HR = 'hr'
ROLE_USER = 'user'
# «Табелчи» роли йўқ (2026-11-26): табелчи ES га логин/парол билан кирмайди, у бошқа тизимда ишлайди,
# ES эса уни фақат тайинлов (Timekeeper) орқали билади. Олдинги «Табелчи» ҳисоблари миграция 0042 да «Фойдаланувчи» бўлди.
ROLE_CHOICES = [
    (ROLE_ADMIN, 'Администратор'),
    (ROLE_HR, 'HR менежер'),
    (ROLE_USER, 'Фойдаланувчи'),
]

# Ходимнинг иш ҳолати (is_active=True бўлган ходим учун): иш жойида ёки вақтинча йўқ.
# NULL — оддий иш ҳолати («Фаол», ишда). Ходим бу ҳолатларда ҳам фаол ҳисобланади: штатдаги ўрнини банд қилиб туради.
WORK_STATUS_VACATION = 'vacation'
WORK_STATUS_STUDY_LEAVE = 'study_leave'
WORK_STATUS_BUSINESS_TRIP = 'business_trip'
WORK_STATUS_SICK_LEAVE = 'sick_leave'
WORK_STATUS_CHILDCARE_LEAVE = 'childcare_leave'
WORK_STATUS_OVER_STAFF = 'over_staff'   # «св.шт.» — штатдан ташқари
WORK_STATUS_CHOICES = [
    (WORK_STATUS_VACATION, 'Меҳнат таътилида'),
    (WORK_STATUS_STUDY_LEAVE, 'Ўқув таътилида'),
    (WORK_STATUS_BUSINESS_TRIP, 'Хизмат сафарида'),
    (WORK_STATUS_SICK_LEAVE, 'Касаллик таътилида'),
    (WORK_STATUS_CHILDCARE_LEAVE, 'Бола парваришлаш таътилида'),
    (WORK_STATUS_OVER_STAFF, 'св.шт.'),
]

# Буйруқ ва муддат билан бериладиган таътиллар ва хизмат сафари (EmployeeVacation). Қиймати — шу давомдаги иш ҳолати.
LEAVE_TYPE_CHOICES = [
    (WORK_STATUS_VACATION, 'Меҳнат таътили'), (WORK_STATUS_STUDY_LEAVE, 'Ўқув таътили'), (WORK_STATUS_BUSINESS_TRIP, 'Хизмат сафари'),
]

# Ходим формасидаги «Ҳолати» танлови: Фаол + юқоридаги ҳолатлар + Фаол эмас.
STATUS_WORKING = 'working'
STATUS_INACTIVE = 'inactive'
EMPLOYEE_STATUS_CHOICES = [(STATUS_WORKING, 'Фаол'), *WORK_STATUS_CHOICES, (STATUS_INACTIVE, 'Фаол эмас')]


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile', verbose_name='Фойдаланувчи')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_USER, verbose_name='Рол')
    face_image = models.ImageField(upload_to='user_face_images/', null=True, blank=True, verbose_name='Юзнинг эталон тасвири')
    # «Face ID орқали кириш»: администратор ва HR менежер логин/паролдан кейин юз орқали тасдиқланади.
    # Администратор «Фойдаланувчилар рухсатлари» саҳифасида ходим учун ўчириши мумкин (фақат логин ва парол).
    face_id_login_enabled = models.BooleanField(default=True, verbose_name='Face ID орқали кириш')

    class Meta:
        verbose_name = 'Фойдаланувчи профили'
        verbose_name_plural = 'Фойдаланувчи профиллари'

    def __str__(self):
        return f'{self.user.username} — {self.get_role_display()}'

    @property
    def avatar_image(self):
        employee = getattr(self.user, 'employee', None)
        if employee and employee.base_image:
            return employee.base_image
        return self.face_image

    @property
    def requires_face_id_login(self):
        return self.role in {ROLE_ADMIN, ROLE_HR} and self.face_id_login_enabled


class Department(models.Model):
    name = models.CharField(max_length=255, unique=True, verbose_name='Цех номи')
    boss_full_name = models.CharField(max_length=255, blank=True, verbose_name='Цех раҳбари')
    # Лотинча (янги алифбо) номлар — сайтнинг «Özbek (lotin)» тили учун. Бўш бўлса, кириллчадан автоматик ўгирилади.
    name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Цех номи (лотин)')
    boss_full_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Цех раҳбари (лотин)')
    sort_order = models.PositiveIntegerField(default=0, db_index=True, verbose_name='Тартиб рақами')

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name = 'Цех'
        verbose_name_plural = 'Цехлар'

    def save(self, *args, **kwargs):
        if not self.sort_order:
            match = re.match(r'^\s*(\d+)', self.name or '')
            if match:
                self.sort_order = int(match.group(1))
            else:
                max_sort_order = Department.objects.exclude(pk=self.pk).aggregate(models.Max('sort_order'))['sort_order__max'] or 0
                self.sort_order = max_sort_order + 1

        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class PositionCategory(models.Model):
    """Лавозим тоифаси (Раҳбар, Мутахассис, Ишчи, Хизматчи, …). Рўйхатни администратор ходим формасидан тўлдиради."""
    name = models.CharField(max_length=100, unique=True, verbose_name='Лавозим тоифаси номи')
    name_latin = models.CharField(max_length=100, blank=True, default='', verbose_name='Номи (лотин)')

    class Meta:
        ordering = ['id']   # бошланғич тоифалар берилган тартибда, янгилари охирида
        verbose_name = 'Лавозим тоифаси'
        verbose_name_plural = 'Лавозим тоифалари'

    def __str__(self):
        return self.name


class EmployeeCategory(models.Model):
    """Ходимлар тоифаси (Бошқарув ходимлари, Мутахассислар, Техник ходимлар, …). Рўйхатни администратор ходим формасидан тўлдиради."""
    name = models.CharField(max_length=100, unique=True, verbose_name='Ходимлар тоифаси номи')
    name_latin = models.CharField(max_length=100, blank=True, default='', verbose_name='Номи (лотин)')

    class Meta:
        ordering = ['id']   # бошланғич тоифалар берилган тартибда, янгилари охирида
        verbose_name = 'Ходимлар тоифаси'
        verbose_name_plural = 'Ходимлар тоифалари'

    def __str__(self):
        return self.name


class WorkSchedule(models.Model):
    """Иш тартиби (5 кунлик иш ҳафтасида, Сменада, …). Рўйхатни администратор ходим формасидан тўлдиради."""
    name = models.CharField(max_length=100, unique=True, verbose_name='Иш тартиби номи')
    name_latin = models.CharField(max_length=100, blank=True, default='', verbose_name='Номи (лотин)')

    class Meta:
        ordering = ['id']   # бошланғич қийматлар берилган тартибда, янгилари охирида
        verbose_name = 'Иш тартиби'
        verbose_name_plural = 'Иш тартиблари'

    def __str__(self):
        return self.name


class Section(models.Model):
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name='sections', verbose_name='Цех')
    name = models.CharField(max_length=255, verbose_name='Бўлим номи')
    name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Бўлим номи (лотин)')
    code = models.CharField(max_length=50, blank=True, default='', verbose_name='Бўлим ID си')
    # Вложенные отделы: NULL — отдел верхнего уровня (так у всех существующих записей).
    # RESTRICT: отдел с вложенными нельзя удалить «молча» вместе со всем поддеревом, но при удалении
    # самого цеха всё дерево уходит вместе с ним (PROTECT запретил бы и это).
    parent = models.ForeignKey(
        'self', on_delete=models.RESTRICT, null=True, blank=True,
        related_name='children', verbose_name='Юқори бўлим',
    )

    class Meta:
        ordering = ['department__sort_order', 'department__name', 'name']
        verbose_name = 'Бўлим'
        verbose_name_plural = 'Бўлимлар'
        unique_together = [('department', 'name')]
        constraints = [
            # «ID отдела» уникален только среди «соседей» (отделов с одним и тем же родителем):
            # отделы верхнего уровня нумеруются внутри цеха, вложенные — внутри своего родителя.
            # Два условных ограничения, потому что NULL-родитель в обычном UNIQUE «не равен» другому NULL.
            models.UniqueConstraint(
                fields=['department', 'code'],
                condition=models.Q(parent__isnull=True) & ~models.Q(code=''),
                name='employees_section_toplevel_code_unique',
            ),
            models.UniqueConstraint(
                fields=['parent', 'code'],
                condition=models.Q(parent__isnull=False) & ~models.Q(code=''),
                name='employees_section_child_code_unique',
            ),
        ]

    def __str__(self):
        return f'{self.department.name} / {self.name}'


class StaffPosition(models.Model):
    """Штатная должность цеха или отдела (страница «Штат бирлиги ва лавозим»).

    Живёт в отдельной таблице и не меняет Employee/Department/Section: количество
    занятых мест считается на лету по совпадению Employee.position, поэтому
    «Бўш иш ўрни» нигде не хранится и не может разойтись с данными сотрудников.

    section=NULL означает должность самого цеха; иначе должность отдела
    (department при этом всегда равен section.department).

    Название в пределах цеха/отдела может повторяться. Сотрудник, назначенный через страницу штата, привязан
    к своей строке (Employee.staff_position) и остаётся в ней. Сотрудники без привязки (должность введена в
    карточке или импортом) делят свободные места одноимённых строк по порядку id, остаток уходит на последнюю.
    """

    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name='staff_positions', verbose_name='Цех')
    section = models.ForeignKey(Section, on_delete=models.CASCADE, null=True, blank=True, related_name='staff_positions', verbose_name='Бўлим')
    name = models.CharField(max_length=255, verbose_name='Лавозим')
    # Лотинчаси (янги алифбо): бўш — лотин тилида ҳам кириллчаси. Ходим шу лавозимга қўйилганда position_latin га ўтади.
    name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Лавозим (лотин)')
    # Дробные ставки (0,5 / 0,25 / 1,5) допустимы; раньше было целое число (PositiveIntegerField).
    staff_count = models.DecimalField(max_digits=9, decimal_places=2, default=1, verbose_name='Штат бирлиги')
    salary = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True, verbose_name='Маош')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Яратилган')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Янгиланган')

    class Meta:
        ordering = ['id']
        verbose_name = 'Штат лавозими'
        verbose_name_plural = 'Штат лавозимлари'
        # Уникальности названия нет намеренно: в одном цехе/отделе можно завести должность с тем же
        # названием ещё раз (сотрудник привязан к своей строке — Employee.staff_position; см. staff.distribute_unbound).

    def __str__(self):
        unit = self.section if self.section_id else self.department
        return f'{unit} — {self.name}'

    def save(self, *args, **kwargs):
        if self.section_id:
            self.department_id = self.section.department_id
        super().save(*args, **kwargs)


class Employee(models.Model):
    source_system = models.CharField(max_length=100, default='default', verbose_name='Манба тизим')
    external_id = models.CharField(max_length=100, blank=True, default='', verbose_name='Ташқи ID')
    first_name = models.CharField(max_length=255, verbose_name='Исм')
    last_name = models.CharField(max_length=255, verbose_name='Фамилия')
    surname = models.CharField(max_length=255, blank=True, default='', verbose_name='Отасининг исми')
    # Лотинча (янги алифбо) қийматлар — сайтнинг «Özbek (lotin)» тили учун; «Excel дан тўлиқ импорт» тўлдиради.
    # Бўш бўлса, кириллчадан автоматик ўгирилади (employees/latin.py). Жинси ва Ҳолати — доим автоматик.
    first_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Исм (лотин)')
    last_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Фамилия (лотин)')
    surname_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Отасининг исми (лотин)')
    tabel_number = models.CharField(max_length=255, unique=True, verbose_name='Табель рақами')
    gender = models.CharField(max_length=8, choices=[('M', 'Эркак'), ('F', 'Аёл')], blank=True, default='', verbose_name='Жинси')
    date_of_birth = models.DateField(null=True, blank=True, verbose_name='Туғилган сана')
    height = models.CharField(max_length=255, blank=True, default='', verbose_name='Бўйи')
    clothe_size = models.CharField(max_length=255, blank=True, default='', verbose_name='Кийим ўлчами')
    special_clothing_size = models.CharField(max_length=255, blank=True, default='', verbose_name='Махсус кийим')
    shoe_size = models.CharField(max_length=255, blank=True, default='', verbose_name='Оёқ кийим')
    jacket_size = models.CharField(max_length=255, blank=True, default='', verbose_name='Куртка')
    tshirt_size = models.CharField(max_length=255, blank=True, default='', verbose_name='Футболка')
    # Шахсий маълумот: фақат администратор ва HR саҳифаларида; API жавобларида берилмайди (EmployeeSerializer: write_only).
    passport_series = models.CharField(max_length=3, blank=True, default='', verbose_name='Паспорт серияси')
    passport_number = models.CharField(max_length=7, blank=True, default='', verbose_name='Паспорт рақами')
    phone_number_1 = models.CharField(max_length=20, blank=True, default='', verbose_name='Телефон 1')
    phone_number_2 = models.CharField(max_length=20, blank=True, default='', verbose_name='Телефон 2')
    login = models.CharField(max_length=150, blank=True, default='', verbose_name='Логин')
    password_hash = models.CharField(max_length=128, blank=True, default='', verbose_name='Парол хеши')
    user = models.OneToOneField(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='employee', verbose_name='Фойдаланувчи')
    base_image = models.ImageField(upload_to='employee_base_images/', null=True, blank=True, verbose_name='Асосий тасвир')
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True, related_name='employees', verbose_name='Цех')
    section = models.ForeignKey(Section, on_delete=models.SET_NULL, null=True, blank=True, related_name='employees', verbose_name='Бўлим')
    position = models.TextField(blank=True, default='', verbose_name='Лавозим')
    position_latin = models.TextField(blank=True, default='', verbose_name='Лавозим (лотин)')
    # Какую именно штатную строку занимает сотрудник (ставится при назначении на странице «Штат бирлиги ва лавозим»).
    # Нужна, когда в одном цехе/отделе несколько одноимённых должностей: по одному названию их не различить.
    # Учитывается, только пока совпадают цех/отдел и название должности; иначе сотрудник считается по названию.
    staff_position = models.ForeignKey(
        StaffPosition, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='assigned_employees', verbose_name='Штат лавозими',
    )
    # Сколько штатных единиц занимает сотрудник (1 — полная ставка, 0,5 — половина). Вводится при назначении
    # на странице штата; «Банд» должности — сумма этих долей (staff.collect_staff_stats), а не число людей.
    staff_rate = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('1'), verbose_name='Ставка улуши')
    # PROTECT: тоифани ходим бириктирилган бўлса «жим» ўчириб бўлмайди. NULL — тоифа танланмаган (эски ходимлар).
    position_category = models.ForeignKey(
        PositionCategory, on_delete=models.PROTECT, null=True, blank=True,
        related_name='employees', verbose_name='Лавозим тоифаси',
    )
    # Ходимлар тоифаси — «Лавозим тоифаси»дан алоҳида рўйхат. PROTECT ва NULL — юқоридаги каби.
    employee_category = models.ForeignKey(
        EmployeeCategory, on_delete=models.PROTECT, null=True, blank=True,
        related_name='employees', verbose_name='Ходимлар тоифаси',
    )
    # Разряд: 1–2 хонали рақам, охирида ихтиёрий «*» (масалан, 4, 12, 12*). NULL — разряд йўқ.
    grade = models.CharField(max_length=10, null=True, blank=True, verbose_name='Даража (разряд)')
    date_of_employment = models.DateField(null=True, blank=True, verbose_name='Ишга қабул қилинган сана')
    # Ишга қабул қилиш буйруғи: паспорт каби фақат администратор ва HR саҳифаларида (EmployeeSerializer: write_only).
    hire_order_number = models.CharField(max_length=50, blank=True, default='', verbose_name='Ишга қабул қилиш буйруғи рақами')
    hire_order_date = models.DateField(null=True, blank=True, verbose_name='Ишга қабул қилиш буйруғи санаси')
    date_of_change_position = models.DateField(null=True, blank=True, verbose_name='Лавозим ўзгарган сана')
    slug = models.SlugField(unique=True, blank=True, verbose_name='URL номи (slug)')
    is_active = models.BooleanField(default=True, verbose_name='Фаол')
    # Иш ҳолати (таътил, хизмат сафари, касаллик, бола парвариши). NULL — оддий иш ҳолати. Янги nullable устун, эски маълумотга таъсир қилмайди.
    work_status = models.CharField(max_length=20, choices=WORK_STATUS_CHOICES, null=True, blank=True, verbose_name='Иш ҳолати')
    # Иш тартиби — алоҳида рўйхат (5 кунлик иш ҳафтаси, смена, …). PROTECT ва NULL — юқоридаги тоифалар каби.
    work_schedule = models.ForeignKey(
        WorkSchedule, on_delete=models.PROTECT, null=True, blank=True,
        related_name='employees', verbose_name='Иш тартиби',
    )
    is_deleted = models.BooleanField(default=False, verbose_name='Ўчирилган')
    requires_face_id_checkout = models.BooleanField(default=True, verbose_name='Face ID текшируви талаб қилинади')
    metadata = models.JSONField(default=dict, blank=True, verbose_name='Қўшимча маълумотлар')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Яратилган')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Янгиланган')

    class Meta:
        ordering = ['last_name', 'first_name', 'surname', 'tabel_number']
        verbose_name = 'Ходим'
        verbose_name_plural = 'Ходимлар'
        constraints = [
            models.UniqueConstraint(
                fields=['source_system', 'external_id'],
                condition=~models.Q(external_id=''),
                name='employees_employee_source_external_unique',
            )
        ]

    def __str__(self):
        parts = [self.last_name, self.first_name, self.surname]
        return ' '.join(part for part in parts if part).strip() or self.tabel_number

    @property
    def status_key(self):
        """Формадаги «Ҳолати» қиймати: inactive / vacation / … / working."""
        if not self.is_active:
            return STATUS_INACTIVE
        return self.work_status or STATUS_WORKING

    def save(self, *args, **kwargs):
        if not self.slug:
            slug_parts = [self.tabel_number, self.first_name, self.last_name]
            base_slug = slugify('-'.join(str(part).strip() for part in slug_parts if part)) or 'employee'
            slug_candidate = base_slug
            suffix = 1
            while Employee.objects.filter(slug=slug_candidate).exclude(pk=self.pk).exists():
                suffix += 1
                slug_candidate = f'{base_slug}-{suffix}'
            self.slug = slug_candidate

        super().save(*args, **kwargs)


class EmployeeArchive(models.Model):
    """Меҳнат шартномаси бекор қилинган ходим («Ҳисобот» саҳифаси, employees/archive.py).

    Ходимнинг барча маълумотлари (фото, ҳужжатлар, ўлчамлар, ҳисоб) Employee да қолади, фақат is_deleted=True бўлади —
    шунинг учун у рўйхат, штат, статистика ва бошқа тизимлар API сида кўринмайди. Цех ва бўлим номи шу ерга кўчирилади:
    кейин улар ўчирилса ёки номи ўзгарса ҳам, архивда ходим ишдан бўшаган пайтдагиси туради.
    """

    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name='archive_record', verbose_name='Ходим')
    dismissal_date = models.DateField(verbose_name='Ишдан бўшатилган сана')
    order_number = models.CharField(max_length=50, verbose_name='Буйруқ рақами')
    order_date = models.DateField(verbose_name='Буйруқ санаси')
    department_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Цех')
    department_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Цех (лотин)')
    section_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Бўлим')
    section_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Бўлим (лотин)')
    archived_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким расмийлаштирган')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Архивга ўтказилган')

    class Meta:
        ordering = ['-dismissal_date', '-id']
        verbose_name = 'Архивдаги ходим'
        verbose_name_plural = 'Архивдаги ходимлар'

    def __str__(self):
        return f'{self.employee} — {self.dismissal_date:%d.%m.%Y}'


class EmployeeTransfer(models.Model):
    """Буйруқ билан бошқа ишга ўтказиш («Бошқа ишга ўтказиш» тугмаси, employees/transfer_views.py). Ҳар бири — алоҳида ёзув.

    Даражаси (разряд) ҳам фақат шу буйруқ билан ўзгаради: иш жойи ўзгармаган бўлса ҳам (is_grade_only).
    Ходимнинг буйруқлар тарихи (orders.order_history) учун: ишга қабул қилиш буйруғи Employee нинг ўзида
    (hire_order_*), бекор қилиш буйруғи EmployeeArchive да туради. Цех, бўлим ва лавозим номлари шу ерга кўчирилади:
    улар кейин ўзгарса ёки ўчирилса ҳам, тарихда ўтказилган пайтдагиси қолади.
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='transfers', verbose_name='Ходим')
    order_number = models.CharField(max_length=50, verbose_name='Буйруқ рақами')
    order_date = models.DateField(verbose_name='Буйруқ санаси')
    from_department_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Олдинги цех')
    from_department_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Олдинги цех (лотин)')
    from_section_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Олдинги бўлим')
    from_section_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Олдинги бўлим (лотин)')
    from_position = models.TextField(blank=True, default='', verbose_name='Олдинги лавозим')
    from_position_latin = models.TextField(blank=True, default='', verbose_name='Олдинги лавозим (лотин)')
    from_grade = models.CharField(max_length=3, blank=True, default='', verbose_name='Олдинги даража (разряд)')
    to_department_name = models.CharField(max_length=255, verbose_name='Янги цех')
    to_department_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Янги цех (лотин)')
    to_section_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Янги бўлим')
    to_section_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Янги бўлим (лотин)')
    to_position = models.TextField(verbose_name='Янги лавозим')
    to_position_latin = models.TextField(blank=True, default='', verbose_name='Янги лавозим (лотин)')
    to_grade = models.CharField(max_length=3, blank=True, default='', verbose_name='Янги даража (разряд)')
    transferred_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким расмийлаштирган')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Расмийлаштирилган')

    class Meta:
        ordering = ['id']
        verbose_name = 'Бошқа ишга ўтказиш'
        verbose_name_plural = 'Бошқа ишга ўтказишлар'

    def __str__(self):
        return f'{self.employee} — № {self.order_number}, {self.order_date:%d.%m.%Y}'

    @property
    def is_grade_only(self):
        """Иш жойи ўша-ўша, фақат даражаси ўзгарган."""
        names = ('department_name', 'section_name', 'position')
        same_place = all(getattr(self, f'from_{name}').lower() == getattr(self, f'to_{name}').lower() for name in names)
        return same_place and self.from_grade != self.to_grade


class EmployeePastEmployment(models.Model):
    """Қайта ишга қабул қилинган ходимнинг олдинги (якунланган) иш даври — employees/rehire_views.py.

    Қайта қабул қилинганда Employee даги қабул қилиш буйруғи янгиланади, EmployeeArchive ёзуви эса ўчади (ходим архивдан
    чиқади). Олдинги қабул қилиш ва бекор қилиш буйруқлари йўқолмаслиги учун шу ерга кўчирилади (orders.order_history).
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='past_employments', verbose_name='Ходим')
    hire_date = models.DateField(null=True, blank=True, verbose_name='Ишга қабул қилинган сана')
    hire_order_number = models.CharField(max_length=50, blank=True, default='', verbose_name='Қабул қилиш буйруғи рақами')
    hire_order_date = models.DateField(null=True, blank=True, verbose_name='Қабул қилиш буйруғи санаси')
    department_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Охирги цех')
    department_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Охирги цех (лотин)')
    section_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Охирги бўлим')
    section_name_latin = models.CharField(max_length=255, blank=True, default='', verbose_name='Охирги бўлим (лотин)')
    position = models.TextField(blank=True, default='', verbose_name='Охирги лавозим')
    position_latin = models.TextField(blank=True, default='', verbose_name='Охирги лавозим (лотин)')
    dismissal_date = models.DateField(verbose_name='Ишдан бўшатилган сана')
    order_number = models.CharField(max_length=50, verbose_name='Бекор қилиш буйруғи рақами')
    order_date = models.DateField(verbose_name='Бекор қилиш буйруғи санаси')
    archived_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким бекор қилган')
    archived_at = models.DateTimeField(verbose_name='Архивга ўтказилган')
    rehired_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким қайта қабул қилган')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Қайта қабул қилинган')

    class Meta:
        ordering = ['id']
        verbose_name = 'Олдинги иш даври'
        verbose_name_plural = 'Олдинги иш даврлари'

    def __str__(self):
        return f'{self.employee} — {self.dismissal_date:%d.%m.%Y} гача'


class EmployeeVacation(models.Model):
    """Буйруқ билан берилган меҳнат ёки ўқув таътили, хизмат сафари («Меҳнат муносабатлари» рўйхати). Ҳар бири — алоҳида ёзув (employees/vacations.py).

    Таътил давомида Employee.work_status = leave_type. closed_at бўш — таътил ҳали тугамаган (ёки бошланмаган).
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='vacations', verbose_name='Ходим')
    leave_type = models.CharField(max_length=20, choices=LEAVE_TYPE_CHOICES, default=WORK_STATUS_VACATION, verbose_name='Таътил тури')
    order_number = models.CharField(max_length=50, verbose_name='Буйруқ рақами')
    order_date = models.DateField(verbose_name='Буйруқ санаси')
    start_date = models.DateField(verbose_name='Таътил бошланиши')
    end_date = models.DateField(verbose_name='Таътил тугаши')   # охирги куни: ходим эртасига ишга чиқади
    is_started = models.BooleanField(default=False, verbose_name='Бошланган')
    previous_status = models.CharField(max_length=20, blank=True, default='', verbose_name='Таътилдан олдинги ҳолати')
    returned_date = models.DateField(null=True, blank=True, verbose_name='Муддатидан олдин ишга қайтган сана')
    closed_at = models.DateTimeField(null=True, blank=True, verbose_name='Якунланган')
    closed_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким якунлаган')
    granted_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким расмийлаштирган')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Расмийлаштирилган')

    class Meta:
        ordering = ['id']
        verbose_name = 'Таътил'
        verbose_name_plural = 'Таътиллар'
        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'leave_type'], condition=models.Q(closed_at__isnull=True), name='employee_one_open_leave_of_a_type',
            ),
        ]

    def __str__(self):
        return f'{self.employee} — {self.start_date:%d.%m.%Y}–{self.end_date:%d.%m.%Y}'

    @property
    def days(self):
        return (self.end_date - self.start_date).days + 1


class BnpzIdClient(models.Model):
    client_id = models.CharField(max_length=100, unique=True, verbose_name='Мижоз ID си')
    name = models.CharField(max_length=200, verbose_name='Номи')
    client_secret = models.CharField(max_length=255, verbose_name='Мижоз сири (client secret)')
    allowed_redirects = models.TextField(
        blank=True, default='',
        verbose_name='Рухсат этилган redirect URI лар',
        help_text='Ҳар бир қаторда битта URI',
    )
    access_check_url = models.URLField(
        blank=True, default='',
        verbose_name='Рухсатни текшириш URL и',
        help_text='Бўш қолдирилса, тизимга кирган барча фойдаланувчиларга рухсат берилади',
    )
    is_active = models.BooleanField(default=True, verbose_name='Фаол')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Яратилган')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Янгиланган')

    class Meta:
        # Номи «bnpzID» билан бошланмайди: админ биринчи ҳарфни катта қилиб «BnpzID» деб кўрсатарди.
        verbose_name = 'Мижоз (bnpzID)'
        verbose_name_plural = 'Мижозлар (bnpzID)'
        ordering = ['client_id']

    def __str__(self):
        return f'{self.client_id} ({self.name})'

    def get_allowed_redirects_list(self):
        return [line.strip() for line in self.allowed_redirects.splitlines() if line.strip()]

    def to_config_dict(self):
        return {
            'name': self.name,
            'client_secret': self.client_secret,
            'allowed_redirects': self.get_allowed_redirects_list(),
            'access_check_url': self.access_check_url or '',
        }


class EmployeeCertificate(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='certificates', verbose_name='Ходим')
    serial_number = models.CharField(max_length=64, unique=True, verbose_name='Серия рақами')
    fingerprint_sha256 = models.CharField(max_length=64, unique=True, verbose_name='SHA-256 изи')
    issued_at = models.DateTimeField(auto_now_add=True, verbose_name='Берилган')
    expires_at = models.DateTimeField(verbose_name='Амал қилиш муддати')
    revoked = models.BooleanField(default=False, verbose_name='Бекор қилинган')
    revoked_at = models.DateTimeField(null=True, blank=True, verbose_name='Бекор қилинган сана')
    issued_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким берган')

    class Meta:
        verbose_name = 'Ходимнинг кириш калити'
        verbose_name_plural = 'Ходимларнинг кириш калитлари'
        ordering = ['-issued_at']

    def __str__(self):
        return f'{self.employee} — {self.serial_number}'


class EmployeeBaseImageChangeLog(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='base_image_change_logs', verbose_name='Ходим')
    employee_full_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Ходимнинг Ф.И.Ш.')
    employee_tabel_number = models.CharField(max_length=255, blank=True, default='', verbose_name='Табель рақами')
    changed_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким ўзгартирди (логин)')
    changed_by_user_id = models.CharField(max_length=64, blank=True, default='', verbose_name='Ким ўзгартирди (ID)')
    changed_by_role = models.CharField(max_length=64, blank=True, default='', verbose_name='Ўзгартирувчининг роли')
    old_image = models.CharField(max_length=500, blank=True, default='', verbose_name='Эски тасвир')
    new_image = models.CharField(max_length=500, blank=True, default='', verbose_name='Янги тасвир')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Сана')

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name = 'Асосий тасвир ўзгариши'
        verbose_name_plural = 'Асосий тасвир ўзгаришлари'

    def __str__(self):
        label = self.employee_full_name or str(self.employee)
        return f'{label} — {self.created_at:%Y-%m-%d %H:%M:%S}'


DOCUMENT_PASSPORT = 'passport'
DOCUMENT_DIPLOMA = 'diploma'
DOCUMENT_KIND_CHOICES = [
    (DOCUMENT_PASSPORT, 'Паспорт'),
    (DOCUMENT_DIPLOMA, 'Диплом'),
]


class EmployeeDocument(models.Model):
    """Ходим ҳужжати (PDF): битта паспорт ва бир нечта диплом. Файл /media/ да эмас, ёпиқ жойда (document_storage.py)."""

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='documents', verbose_name='Ходим')
    kind = models.CharField(max_length=20, choices=DOCUMENT_KIND_CHOICES, verbose_name='Ҳужжат тури')
    file = models.FileField(upload_to=employee_document_path, storage=PrivateDocumentStorage(), max_length=255, verbose_name='Файл')
    original_name = models.CharField(max_length=255, verbose_name='Файл номи')
    size = models.PositiveIntegerField(default=0, verbose_name='Ҳажми (байт)')
    uploaded_by_username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким юклаган')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Юкланган')

    class Meta:
        ordering = ['id']
        verbose_name = 'Ходим ҳужжати'
        verbose_name_plural = 'Ходим ҳужжатлари'
        constraints = [
            models.UniqueConstraint(
                fields=['employee'], condition=models.Q(kind=DOCUMENT_PASSPORT), name='employee_document_one_passport',
            ),
        ]

    def __str__(self):
        return f'{self.employee} — {self.get_kind_display()}'


@receiver(post_delete, sender=EmployeeDocument)
def delete_employee_document_file(sender, instance, **kwargs):
    """Файл ёзув билан бирга ўчади — ходимнинг ўзи ўчирилганда ҳам. Транзакция бекор бўлса, файл жойида қолади."""
    storage, name = instance.file.storage, instance.file.name
    if name:
        transaction.on_commit(lambda: storage.delete(name))


class Timekeeper(models.Model):
    """Цехнинг табелчиси: ҳар бир цех учун биттагина ходим, ходим эса фақат битта цехнинг табелчиси бўла олади.

    Бошқа тизим тайинлайди ва олиб ташлайди (employees/timekeepers.py, API_TIMEKEEPER.md) ва табелчи номидан шу цех
    ходимларини API орқали янгилайди. ES ҳисоби (логин/парол, рол) билан боғлиқ эмас: тайинлов уни ўзгартирмайди.
    """

    department = models.OneToOneField(Department, on_delete=models.CASCADE, related_name='timekeeper', verbose_name='Цех')
    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name='timekeeper_assignment', verbose_name='Табелчи')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Тайинланган')

    class Meta:
        ordering = ['department__sort_order', 'department__name']
        verbose_name = 'Табелчи'
        verbose_name_plural = 'Табелчилар'

    def __str__(self):
        return f'{self.department} — {self.employee}'


class EmployeeReplacement(models.Model):
    """Ўринбосар: ходим вақтинча ишда бўлмаганда (таътил, хизмат сафари, касаллик, бола парвариши, фаол эмас)
    унинг ўрнига ишлайдиган, шу цехдаги ходим. Ходим яна «Фаол» ҳолатига қайтса, ёзув ўчади (employees/replacements.py).

    Ходимга биттагина ўринбосар тайинланади; битта ходим бир нечта ходимнинг ўрнига ишлаши мумкин.
    """

    employee = models.OneToOneField(Employee, on_delete=models.CASCADE, related_name='replacement', verbose_name='Ходим (ўрни бўшаган)')
    substitute = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name='replacing', verbose_name='Ўринбосар')
    assigned_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name='Тайинлаган')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Тайинланган')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Янгиланган')

    class Meta:
        verbose_name = 'Ўринбосар'
        verbose_name_plural = 'Ўринбосарлар'
        constraints = [
            models.CheckConstraint(condition=~models.Q(employee=models.F('substitute')), name='employee_replacement_not_self'),
        ]

    def __str__(self):
        return f'{self.employee} → {self.substitute}'


AUDIT_ROLE_SERVICE = 'service'   # бошқа тизим (TB, docflow) сервис калити билан
AUDIT_ROLE_SYSTEM = 'system'     # сервернинг ўзи: буйруқ сатри
AUDIT_ROLE_CHOICES = [*ROLE_CHOICES, (AUDIT_ROLE_SERVICE, 'Бошқа тизим (API)'), (AUDIT_ROLE_SYSTEM, 'Сервер')]

AUDIT_ACTION_CHOICES = [
    ('create', 'Қўшилди'),
    ('update', 'Ўзгартирилди'),
    ('delete', 'Ўчирилди'),
    ('transfer', 'Бошқа ишга ўтказилди'),
    ('dismiss', 'Меҳнат шартномаси бекор қилинди'),
    ('rehire', 'Қайта ишга қабул қилинди'),
    ('vacation', 'Меҳнат таътилига чиқарилди'),
    ('vacation_end', 'Меҳнат таътили якунланди'),
    ('study_leave', 'Ўқув таътилига чиқарилди'),
    ('study_leave_end', 'Ўқув таътили якунланди'),
    ('business_trip', 'Хизмат сафарига юборилди'),
    ('business_trip_end', 'Хизмат сафари якунланди'),
    ('login', 'Тизимга кирди'),
    ('logout', 'Тизимдан чиқди'),
    ('login_failed', 'Кириш уриниши: парол нотўғри'),
    ('export', 'Excel юклаб олинди'),
    ('open', 'Ҳужжат очилди'),
]

AUDIT_OBJECT_CHOICES = [
    ('employee', 'Ходим'),
    ('department', 'Цех'),
    ('section', 'Бўлим'),
    ('staff_position', 'Штат лавозими'),
    ('user', 'Фойдаланувчи ҳисоби'),
    ('position_category', 'Лавозим тоифаси'),
    ('employee_category', 'Ходимлар тоифаси'),
    ('work_schedule', 'Иш тартиби'),
    ('bnpzid_client', 'bnpzID мижози'),
    ('list', 'Рўйхат'),
]


class AuditLog(models.Model):
    """«Амаллар тарихи»: тизимда ким, қачон, нима қилган (employees/audit.py ёзади). Фақат қўшилади — таҳрирланмайди.

    Ҳамма қиймат матн ҳолида кўчирилади (FK йўқ): фойдаланувчи ёки ходим кейин ўчирилса ҳам, тарих ўзгармайди.
    """

    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='Вақти')
    username = models.CharField(max_length=150, blank=True, default='', verbose_name='Ким (логин)')
    user_name = models.CharField(max_length=255, blank=True, default='', verbose_name='Ким (исми)')
    role = models.CharField(max_length=20, blank=True, default='', choices=AUDIT_ROLE_CHOICES, verbose_name='Роли')
    ip = models.CharField(max_length=45, blank=True, default='', verbose_name='IP манзил')
    action = models.CharField(max_length=20, choices=AUDIT_ACTION_CHOICES, verbose_name='Амал')
    object_type = models.CharField(max_length=20, blank=True, default='', choices=AUDIT_OBJECT_CHOICES, verbose_name='Объект тури')
    object_id = models.BigIntegerField(null=True, blank=True, verbose_name='Объект ID си')
    object_name = models.CharField(max_length=500, blank=True, default='', verbose_name='Объект')
    # [{field, old, new, ui}]: ui=True — қиймат сайт матни («Ҳа», «Эркак»), маълумот эмас: лотин тилида ўгирилади.
    changes = models.JSONField(default=list, blank=True, verbose_name='Ўзгаришлар')
    note = models.CharField(max_length=255, blank=True, default='', verbose_name='Изоҳ')

    class Meta:
        ordering = ['-id']
        verbose_name = 'Амал'
        verbose_name_plural = 'Амаллар тарихи'
        indexes = [
            models.Index(fields=['role', 'username'], name='audit_role_username'),
            models.Index(fields=['object_type', 'object_id'], name='audit_object'),
        ]

    def __str__(self):
        return f'{self.created_at:%d.%m.%Y %H:%M} {self.username}: {self.get_action_display()} — {self.object_name}'
