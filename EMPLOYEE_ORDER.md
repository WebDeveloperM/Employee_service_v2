# Xodimlar ro'yxati tartibi (employee_service kabi)

employee_service (ES) xodimlarni familiya bo'yicha emas, **shtat daraxti** bo'yicha chiqaradi:
**sex → bo'lim → lavozim**, shu uchalasi bir xil bo'lsa — familiya. Bu hujjat boshqa loyihada
xuddi shu tartibni qanday olishni tushuntiradi.

Manba kod: `employees/staff.py` (`StaffTreeOrder`), `employees/ordering.py` (`order_sections_by_code`).

## 1. Tartib kaliti

Har bir xodim uchun uch sondan iborat kalit hisoblanadi va ro'yxat shu kalit bo'yicha saralanadi:

```text
kalit = (sex_rank, bo'lim_rank, lavozim_rank)
```

Saralash **barqaror**: kaliti bir xil xodimlar avvalgi tartibida qoladi, ya'ni
`last_name, first_name, surname, tabel_number` bo'yicha. Shuning uchun avval shu to'rt maydon bilan
saralanadi, keyin kalit bilan.

| Daraja | Nima bo'yicha | Qayerdan olinadi |
|---|---|---|
| 1. Sex | `Department.sort_order` ("Цех ID си"); ikkita sex qat'iy tepada | `GET /api/v1/departments/` |
| 2. Bo'lim | Daraxt: ota-bo'lim, undan keyin ichki bo'limlari; birodarlar `Section.code` ("ID бўлим") bo'yicha | `GET /api/v1/sections/` |
| 3. Lavozim | Lavozimning "Штат бирлиги ва лавозим" sahifasidagi o'rni (`StaffPosition.id` o'sishi) | faqat ES sessiyasi, 5-bo'limga qarang |
| 4. Familiya | `last_name, first_name, surname, tabel_number` | `GET /api/v1/employees/` |

## 2. Qoidalar

**Sex tartibi.** Tepada:
1. nomi "Раҳбарият" (yoki "Рахбарият") bilan boshlanadigan sex;
2. nomi `20` raqami bilan boshlanadigan sex ("20-Цех Завод бошқармаси"; "200-…" emas).

Qolgan sexlar `sort_order` o'sishi bo'yicha, teng bo'lsa nomi bo'yicha.

**Bo'lim tartibi.**
- Xodimi bo'limsiz (faqat sexda) bo'lsa, u sexning bo'limli xodimlaridan **oldin** turadi.
- Bo'limlar sex ichida daraxt bo'yicha: ota-bo'lim, uning ichki bo'limlari (chuqurlikka qarab), keyin keyingi ota-bo'lim.
- Bir ota ostidagi bo'limlar `code` bo'yicha:
  1. sonli kodlar o'sish tartibida (`1, 2, 10`, matn tartibi `1, 10, 2` emas);
  2. sonli bo'lmagan kodlar;
  3. kodi bo'sh bo'limlar, nomi bo'yicha.

**Lavozim tartibi.**
- Lavozim tartibi shu sex/bo'limning shtat lavozimlari ro'yxatidagi o'ringa teng.
- Xodimning `position` matni shtat lavozimi nomi bilan solishtiriladi. Katta-kichik harf va ortiqcha probellar hisobga olinmaydi: `"  Слесарь "` = `"слесарь"`.
- Moslik **o'sha sex/bo'lim ichida** qidiriladi. Bo'limli xodim o'z bo'limi lavozimlari bilan, bo'limsiz xodim sexning o'z lavozimlari bilan solishtiriladi.
- Shtatda yo'q lavozim shtatdagilardan keyin turadi, ular orasida familiya tartibi.
- **Shogird** (lavozimida `шогирд` yoki `шогирт` so'zi bor: "Муҳандис-технолог шогирди") o'z bo'limining **eng oxirida**, shtatda yo'q lavozimlardan ham keyin turadi. `шогирдлар…` ("Шогирдлар устаси") shogird hisoblanmaydi.
- Shtat lavozimlari umuman yo'q bo'lsa, daraja o'tkazib yuboriladi (hamma lavozim bir xil).

## 3. Ma'lumot olish

| Ma'lumot | So'rov | Kerakli maydonlar |
|---|---|---|
| Xodimlar | `GET /api/v1/employees/?no_pagination=true` | `id`, `department_id`, `section_id`, `position`, `last_name`, `first_name`, `surname`, `tabel_number` |
| Sexlar | `GET /api/v1/departments/` | `id`, `name`, `sort_order` |
| Bo'limlar | `GET /api/v1/sections/` | `id`, `code`, `name`, `parent_id`, `department.id` |

- Autentifikatsiya: `X-Employee-Service-Key: <kalit>` sarlavhasi.
- Sexlar va bo'limlar sahifalanishi mumkin. **Barcha sahifalarni** oling (`next` bo'yicha), aks holda daraxt to'liq bo'lmaydi.
- Bo'lim javobida sex `department: {id, ...}` ichida keladi, alohida `department_id` maydoni yo'q.
- Ro'yxatni **butun** to'plam bo'yicha saralang, keyin sahifalang. ES ham avval hamma id'larni saralaydi, keyin sahifa kesadi.
- O'chirilgan xodimlar (`is_deleted=true`) ro'yxatga kirmaydi.

## 4. Namuna kod (Python)

Bu kod ES'ning `StaffTreeOrder` klassi bilan solishtirib tekshirilgan: bir xil ma'lumotda bir xil tartib chiqadi.

```python
import re
from collections import defaultdict

LEADERSHIP = re.compile(r'^\s*ра[хҳ]барият', re.IGNORECASE)
PINNED = (LEADERSHIP, re.compile(r'^\s*20(?!\d)'))   # "Раҳбарият", "20-Цех…"
NUMERIC_CODE = re.compile(r'^[0-9]{1,18}$')
APPRENTICE = re.compile(r'шогир[дт](?!лар)', re.IGNORECASE)


def norm(value):
    return ' '.join(str(value or '').split()).casefold()


def department_key(department):          # {'id', 'name', 'sort_order'}
    name = department['name'] or ''
    for rank, pattern in enumerate(PINNED):
        if pattern.match(name):
            return (0, rank, department['sort_order'], name)
    return (1, 0, department['sort_order'], name)


def section_key(section):                # {'id', 'code', 'name', 'department_id', 'parent_id'}
    code = section.get('code') or ''
    if NUMERIC_CODE.match(code):
        return (0, int(code), code, section['name'], section['id'])
    return (2 if code == '' else 1, 0, code, section['name'], section['id'])


def unit_of(department_id, section_id):
    return ('section', section_id) if section_id else ('department', department_id)


def build_ranks(departments, sections, staff_positions):
    """staff_positions: [{'id', 'department_id', 'section_id', 'name'}]; yo'q bo'lsa — []."""
    ordered_departments = sorted(departments, key=department_key)
    department_rank = {item['id']: rank for rank, item in enumerate(ordered_departments)}

    children = defaultdict(list)
    for section in sorted(sections, key=section_key):
        children[(section['department_id'], section['parent_id'])].append(section)
    section_rank = {}
    for department in ordered_departments:
        stack = [iter(children.get((department['id'], None), ()))]
        while stack:
            section = next(stack[-1], None)
            if section is None:
                stack.pop()
                continue
            if section['id'] in section_rank:
                continue
            section_rank[section['id']] = len(section_rank)
            stack.append(iter(children.get((department['id'], section['id']), ())))

    position_rank = {}
    for position in sorted(staff_positions, key=lambda item: item['id']):
        unit = unit_of(position['department_id'], position['section_id'])
        position_rank.setdefault((unit, norm(position['name'])), len(position_rank))
    return department_rank, section_rank, position_rank


def order_key(employee, department_rank, section_rank, position_rank):
    department = department_rank.get(employee['department_id'], len(department_rank))
    section = -1 if not employee['section_id'] else section_rank.get(employee['section_id'], len(section_rank))
    if APPRENTICE.search(employee['position'] or ''):
        position = len(position_rank) + 1            # shogird: bo'limining eng oxirida
    elif position_rank:
        unit = unit_of(employee['department_id'], employee['section_id'])
        position = position_rank.get((unit, norm(employee['position'])), len(position_rank))
    else:
        position = 0
    return (department, section, position)


def sort_employees(employees, departments, sections, staff_positions=()):
    ranks = build_ranks(departments, sections, list(staff_positions))
    by_name = sorted(employees, key=lambda e: (e['last_name'], e['first_name'], e['surname'], e['tabel_number']))
    return sorted(by_name, key=lambda e: order_key(e, *ranks))   # Python'da sorted barqaror
```

Foydalanish: `sort_employees(employees, departments, sections)`. Nom bo'yicha dastlabki saralash
(`by_name`) kalit bir xil bo'lganlarning tartibini beradi.

API javobini kodga berishdan oldin bo'limga `department_id` qo'shing: `section['department_id'] = section['department']['id']`.

## 5. Cheklov: shtat lavozimlari service key bilan olinmaydi

3-daraja (lavozim) uchun shtat lavozimlari ro'yxati kerak. U faqat ES'ning `/api/template/staff/positions/`
endpointida bor. Bu endpoint **faqat tizimga kirgan admin/HR sessiyasi** bilan ishlaydi, service key bilan emas.
`/api/v1/` da shtat lavozimlari yo'q. `/api/v1/employees/` ro'yxati esa tartiblanmagan.

Variantlar:

1. **ES'ga service key bilan o'qiladigan endpoint qo'shish**, masalan `GET /api/v1/staff-positions/`
   (`id`, `department_id`, `section_id`, `name`). Bu eng to'g'ri yo'l: 4-bo'limdagi kod 1:1 ishlaydi.
2. **ES tayyor tartiblangan ro'yxat bersin** (masalan, `?ordering=staff`). Boshqa loyihada hisoblash kerak bo'lmaydi.
3. **Lavozim tartibini o'z loyihangizda saqlash** (qo'lda kiritilgan ro'yxat). Ammo ES'dagi tartib o'zgarsa, ikki joyni yangilash kerak.
4. **Lavozim darajasiz**: `sort_employees(employees, departments, sections)` (shtat berilmasa). Natija sex → bo'lim → familiya;
   faqat bir bo'lim ichidagi lavozim ketma-ketligi ES'dan farq qiladi.

Yana bir tayyor yo'l: `GET /api/v1/timekeeper/{tabel}/employees/` ES kabi tartiblangan ro'yxat beradi, lekin faqat **bitta
sex** (tabelchi sexi) xodimlari uchun.

## 6. Kichik tafsilotlar

- Sex tartibi (Python'da `sorted`) ES bilan aynan bir xil. Bo'limlar tartibini ES bazada hisoblaydi: sonli bo'lmagan kodlar va nomlar tengligida
  bazaning matn tartibi (collation) ozgina farq qilishi mumkin. Odatda kodlar sonli, shuning uchun farq sezilmaydi.
- Familiya tartibi ham bazada hisoblanadi (PostgreSQL). Katta-kichik harfli kirill nomlarda Python'ning oddiy matn tartibi
  bazanikidan farq qilishi mumkin.
- Xodim ro'yxatda ko'rsatilgan sex yoki bo'limi daraxtda topilmasa (masalan, ma'lumot hali yangilanmagan), u oxirida turadi.
