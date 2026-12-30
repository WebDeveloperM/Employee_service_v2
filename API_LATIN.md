# Lotincha ma'lumotlar API — employee_service (ES)

Bu hujjat ES ma'lumotlarini ishlatadigan **boshqa tizimlar** (TB / ppe_product, docflow va keyingilari) dasturchilari uchun.
Unda ES xodim, sex va bo'lim nomlarini **lotin yozuvida** qanday berishi, ularni qanday ko'rsatish, qidirish va yozish kerakligi
yozilgan.

Hujjatdagi har bir lotincha maydon, manzil va xato matni kodga mos: bu testlar bilan tekshiriladi (`employees/test_api_latin.py`).

- Manzil: `https://192.168.101.6:5000/api/v1/`
- Interaktiv hujjat (Swagger): `https://192.168.101.6:5000/api/docs/`
- Format: JSON, UTF-8.
- Umumiy integratsiya: [`API_INTEGRATION.md`](API_INTEGRATION.md). Tabelchi API (docflow): [`API_TIMEKEEPER.md`](API_TIMEKEEPER.md).

## 1. Qisqacha

1. ES har bir nomni **ikki yozuvda** saqlaydi:
   - `X` — kirill yozuvida. Bu asosiy qiymat, doim to'ldirilgan va avvalgidek o'zgarmagan.
   - `X_latin` — lotin yozuvida. Bu ixtiyoriy qiymat, **yangi alifboda** (ö, ğ, ş, ç; 2-bo'lim).
2. `X_latin` bo'sh (`""`) bo'lsa, lotinchasi **hali kiritilmagan**. Lotin tilidagi ekranda shunda `X` (kirillcha) ko'rsatiladi.
   ES saytining «Özbek (lotin)» tili ham aynan shunday ishlaydi:

   ```text
   ko'rsatiladigan qiymat = X_latin bo'sh bo'lmasa X_latin, aks holda X
   ```

3. Bir nechta qismdan iborat qiymatlar uchun ES **tayyor** maydon beradi. Ularda shu qoida har bir qismga qo'llangan,
   shuning uchun ularni to'g'ridan-to'g'ri ko'rsating:
   - `full_name_latin` — to'liq ism;
   - `path_latin` — bo'lim yo'li;
   - `status_label_latin` va `label_latin` — holat va jins yorliqlari.
4. ES ma'lumotni **avtomatik o'girmaydi** (kirilldan lotinga harfma-harf). Sizning tizim ham o'girmasin: 9-bo'lim.
5. Lotincha maydonlar faqat **qo'shimcha**. Kirillcha maydonlar, manzillar va avvalgi javoblar o'zgarmadi, shuning uchun
   mavjud integratsiya buzilmaydi.

## 2. Lotin alifbosi

ES lotincha qiymatlarni **yangi alifboda** saqlaydi va qaytaradi:

| Kirill | Lotin (ES) | Eski yozuv (ES qabul qiladi va o'giradi) |
|---|---|---|
| Ў ў | **Ö ö** | Oʻ oʻ, O' o' |
| Ғ ғ | **Ğ ğ** | Gʻ gʻ, G' g' |
| Ш ш | **Ş ş** | Sh sh |
| Ч ч | **Ç ç** | Ch ch |
| ъ | `'` (tutuq belgisi) | — |

Qolgan harflar odatdagi lotin yozuvidagidek: х → x, ҳ → h, қ → q, й → y, ё → yo, ю → yu, я → ya.
Misollar: «Шукрулла» → `Şukrulla`, «Ғуломова» → `Ğulomova`, «Акрам ўғли» → `Akram öğli`.

- Javobdagi `*_latin` qiymatlarda eski yozuv **bo'lmaydi**: ES ularni yozishda yangi alifboga o'giradi (6-bo'lim).
- Shrift tanlaganda Ö, Ğ, Ş, Ç harflari borligini tekshiring.
- Saralash (`ORDER BY`) va taqqoslashda bu harflar oddiy lotin harflaridan boshqa harf: «Şukrulla» ≠ «Sukrulla».

## 3. Autentifikatsiya

Avvalgidek, har bir so'rovga **xizmat kaliti** qo'shiladi:

```http
X-Employee-Service-Key: <KALIT>
```

yoki `Authorization: Bearer <KALIT>`.

Kalitni faqat **server tomonida** saqlang. Batafsil: `API_TIMEKEEPER.md`, 2-bo'lim. Lotincha maydonlar uchun alohida
kalit, parametr yoki manzil **kerak emas**: ular oddiy javoblarda qaytadi.

## 4. Qaysi javobda qaysi lotincha maydon bor

### 4.1 Xodimlar — `GET /api/v1/employees/` va `GET /api/v1/employees/{slug}/`

| Maydon | Kirillchasi | Ma'nosi |
|---|---|---|
| `first_name_latin` | `first_name` | Ism |
| `last_name_latin` | `last_name` | Familiya |
| `surname_latin` | `surname` | Otasining ismi |
| `position_latin` | `position` | Lavozim |
| `full_name_latin` | `full_name` | To'liq ism, **tayyor** (familiya, ism, otasining ismi; har bir qism `X_latin`, bo'lmasa `X`) |
| `department.name_latin` | `department.name` | Sex nomi |
| `department.boss_full_name_latin` | `department.boss_full_name` | Sex rahbari |
| `section.name_latin` | `section.name` | Bo'lim nomi |
| `section.path_latin` | `section.path` | Bo'lim yo'li, **tayyor** («Ota-bo'lim / Bo'lim»; har bir bo'lim `name_latin`, bo'lmasa `name`) |
| `section.department.name_latin`, `section.department.boss_full_name_latin` | `section.department.…` | Bo'lim ichidagi sex |
| `position_category.name_latin` | `position_category.name` | Lavozim toifasi |
| `employee_category.name_latin` | `employee_category.name` | Xodimlar toifasi |
| `work_schedule.name_latin` | `work_schedule.name` | Ish tartibi |

Javob (qisqartirilgan: faqat nom maydonlari):

```json
{
  "id": 7693,
  "slug": "7693-shukrulla",
  "tabel_number": "7693",
  "first_name": "Шукрулла",
  "last_name": "Рўзиев",
  "surname": "Раҳматович",
  "full_name": "Рўзиев Шукрулла Раҳматович",
  "full_name_latin": "Röziev Şukrulla Раҳматович",
  "first_name_latin": "Şukrulla",
  "last_name_latin": "Röziev",
  "surname_latin": "",
  "position": "Бўлим бошлиғи",
  "position_latin": "Bölim boşliği",
  "department": {"id": 4, "name": "20-цех Завод бошқармаси", "name_latin": "20-sex Zavod boşqarmasi",
                 "boss_full_name": "Болтаев А.И.", "boss_full_name_latin": "Boltayev A.I.", "sort_order": 2},
  "section": {"id": 12, "code": "3", "name": "Юридик бўлим", "name_latin": "", "department": {"…": "sex, yuqoridagidek"},
              "parent_id": 5, "path": "Юридик хизмати / Юридик бўлим", "path_latin": "Yuridik xizmati / Юридик бўлим",
              "depth": 1, "children_count": 0},
  "position_category": {"id": 1, "name": "Раҳбар", "name_latin": "Rahbar"},
  "employee_category": null,
  "work_schedule": {"id": 1, "name": "5 кунлик иш ҳафтасида", "name_latin": "5 kunlik iş haftasida"},
  "…": "qolgan maydonlar avvalgidek"
}
```

Bu misolda otasining ismi va «Юридик бўлим» uchun lotinchasi hali kiritilmagan. Shuning uchun `full_name_latin` va
`path_latin` ichida ular kirillcha qolgan.

### 4.2 Sexlar — `GET /api/v1/departments/` va `GET /api/v1/departments/{id}/`

| Maydon | Kirillchasi |
|---|---|
| `name_latin` | `name` |
| `boss_full_name_latin` | `boss_full_name` |

### 4.3 Bo'limlar — `GET /api/v1/sections/` va `GET /api/v1/sections/{id}/`

| Maydon | Kirillchasi |
|---|---|
| `name_latin` | `name` |
| `path_latin` | `path` (tayyor, 4.1 dagi kabi) |
| `department.name_latin`, `department.boss_full_name_latin` | `department.…` |

### 4.4 Face ID istisnolari — `GET /api/v1/employees/face-id-exemptions/`

- Ro'yxatdagi har bir xodimda `first_name_latin`, `last_name_latin`, `surname_latin` va `position_latin` bor.
- `PATCH /api/v1/employees/{slug}/face-id-exemption/` javobidagi `employee` ichida `full_name_latin` bor.

### 4.5 Tabelchi API (docflow) — `/api/v1/timekeeper-assignments/…` va `/api/v1/timekeeper/{timekeeper_tabel}/…`

To'liq tavsif: `API_TIMEKEEPER.md`. Lotincha maydonlar:

| Qayerda | Maydonlar |
|---|---|
| Sex obyekti (`department`) — hamma javoblarda, `409` xatosidagi `department` ham | `name_latin` |
| Tabelchi obyekti (`timekeeper`) | `full_name_latin`, `position_latin` |
| `PUT` javobidagi `replaced` | `full_name_latin` |
| Xodim obyekti | `first_name_latin`, `last_name_latin`, `surname_latin`, `full_name_latin`, `position_latin`, `status_label_latin` |
| Xodimdagi `section` | `name_latin`, `path_latin` |
| Xodimdagi `replacement` (o'rinbosar) | `full_name_latin` |
| `reference/` → `department` | `name_latin` |
| `reference/` → `sections[]` | `name_latin`, `path_latin` |
| `reference/` → `position_categories[]`, `employee_categories[]`, `work_schedules[]` | `name_latin` |
| `reference/` → `statuses[]`, `genders[]` | `label_latin` |

`status_label_latin` va `label_latin` — ES saytining lotin tilidagi yorliqlari. Ular ma'lumot emas, sayt matni, shuning
uchun **doim to'ldirilgan** (kirilldan o'girilgan):

| `value` | `label` | `label_latin` |
|---|---|---|
| `working` | Фаол | `Faol` |
| `vacation` | Меҳнат таътилида | `Mehnat ta'tilida` |
| `study_leave` | Ўқув таътилида | `Öquv ta'tilida` |
| `business_trip` | Хизмат сафарида | `Xizmat safarida` |
| `sick_leave` | Касаллик таътилида | `Kasallik ta'tilida` |
| `childcare_leave` | Бола парваришлаш таътилида | `Bola parvarişlaş ta'tilida` |
| `over_staff` | св.шт. | `sv.şt.` |
| `inactive` | Фаол эмас | `Faol emas` |
| `M` (jins) | Эркак | `Erkak` |
| `F` (jins) | Аёл | `Ayol` |

### 4.6 Lotinchasi yo'q joylar

Quyidagi joylar faqat kirillcha (yoki manba qanday bergan bo'lsa shunday) qoladi:

- `GET /api/v1/employees/base-image-change-logs/` → `employee_full_name`. Bu rasm almashtirilgan paytdagi yozuv (tarix),
  u keyin o'zgarmaydi. Hozirgi lotincha ism kerak bo'lsa, `employee_slug` bo'yicha xodimni oling.
- `POST /api/v1/auth/bnpzid/exchange/` → `first_name`, `last_name`. Ular bnpzID'dan keladi, ES ma'lumoti emas.
  Lotinchasi kerak bo'lsa, `employee_slug` bo'yicha xodimni oling.
- Xato matnlari (`detail`, maydon xatolari) — kirill (ba'zan ingliz) tilida. Ularni foydalanuvchiga to'g'ridan-to'g'ri
  ko'rsatmang: `code` yoki maydon nomiga qarab o'z matningizni chiqaring.
- Excel fayllar (ES saytidagi eksport va shablonlar) — API emas, ular kirillcha.

## 5. Lotincha qidiruv

`search` parametri lotincha maydonlardan **ham** qidiradi:

| Manzil | Qayerdan qidiradi |
|---|---|
| `GET /api/v1/employees/?search=…` | ism, familiya, otasining ismi, tabel, lavozim, sex, bo'lim, `slug` — kirillchasidan **va** lotinchasidan |
| `GET /api/v1/timekeeper/{timekeeper_tabel}/employees/?search=…` | ism, familiya, otasining ismi, tabel, lavozim — kirillchasidan **va** lotinchasidan; bir nechta so'z bo'lsa, hammasi mos kelishi kerak |
| `GET /api/v1/employees/face-id-exemptions/?search=…` | ism, familiya, otasining ismi, tabel, lavozim — kirillchasidan **va** lotinchasidan |

- Harf registri hisobga olinmaydi: `şukrulla` ham, `ŞUKRULLA` ham topadi.
- **Eski yozuvdagi** so'z ham topiladi: `Shukrulla` → ES `Şukrulla` deb ham qidiradi (sh → ş, ch → ç, o' → ö, g' → ğ).
- Maxsus harfsiz yozilgan so'z **topilmaydi**: `Sukrulla` ≠ `Şukrulla`.
- Faqat **kiritilgan** lotincha bo'yicha topadi. Lotinchasi yo'q xodimni lotin harflari bilan topib bo'lmaydi: uni kirillcha
  yoki tabel raqami bo'yicha qidiring.
- URL'dagi kirill va maxsus lotin harflari (ö, ş, …) **protsent-kodlangan** bo'lishi shart: `requests`/`fetch` buni o'zi
  qiladi, `curl` da `-G --data-urlencode "search=Şukrulla"` ishlating.

## 6. Lotinchani yozish

Lotincha qiymatni ES'ga sizning tizim ham yozishi mumkin (xizmat kaliti bilan):

| Manzil | Lotincha maydonlar |
|---|---|
| `PATCH /api/v1/employees/{slug}/` | `first_name_latin`, `last_name_latin`, `surname_latin`, `position_latin` |
| `POST /api/v1/employees/upsert/` | `first_name_latin`, `last_name_latin`, `surname_latin`, `position_latin` |
| `POST /api/v1/departments/`, `PUT`/`PATCH /api/v1/departments/{id}/` | `name_latin`, `boss_full_name_latin` |
| `POST /api/v1/sections/`, `PUT`/`PATCH /api/v1/sections/{id}/` | `name_latin` |
| `PATCH /api/v1/timekeeper/{timekeeper_tabel}/employees/{tabel_number}/` | `first_name_latin`, `last_name_latin`, `surname_latin`, `position_latin` (tabelchi qoidalari bilan: `API_TIMEKEEPER.md`, 5-bo'lim) |

Qoidalar (hamma manzilda bir xil):

- **Eski yozuv yangi alifboga o'giriladi:** `{"first_name_latin": "Shukrulla"}` → `Şukrulla`, `Akram o'g'li` → `Akram öğli`.
  Tutuq belgisining hamma ko'rinishi (`'`, `‘`, `’`, `ʻ`, `ʼ`, `` ` ``, `´`) qabul qilinadi. Ortiqcha bo'shliqlar olib tashlanadi.
- **Ehtiyot bo'ling:** ketma-ket kelgan `s`+`h` va `c`+`h` **doim** `ş` / `ç` bo'ladi. Masalan, «Исҳоқ» ni `Ishoq` deb
  yuborsangiz, `Işoq` saqlanadi. Bunday so'zlarni ES saytida tekshirib chiqing.
- **Kirill harfi bo'lsa — rad etiladi:** `400` va hech narsa saqlanmaydi:

  ```json
  {"first_name_latin": ["Лотин алифбосида ёзинг: қийматда кирилл ҳарфлари бор."]}
  ```

- **Bo'sh qiymat** (`""`) lotinchani o'chiradi: u «kiritilmagan» bo'ladi va lotin tilida kirillchasi ko'rinadi.
- Kirillcha va lotincha maydonlar **bir-biriga bog'lanmagan**: birini o'zgartirish ikkinchisiga tegmaydi. Kirillcha ismni
  tuzatsangiz va lotinchasini ham bilsangiz, **ikkalasini bitta so'rovda** yuboring. Aks holda lotinchasi eskicha qoladi.
- Kirillcha maydon **majburiy** bo'lgan joyda (yangi xodimning ismi va familiyasi, sex va bo'lim nomi) faqat lotincha
  yuborish yetarli emas.
- Uzunlik: `first_name_latin`, `last_name_latin`, `surname_latin` ≤ 255; sex va bo'lim nomlari, `boss_full_name_latin` ≤ 255;
  `position_latin` — cheklanmagan.

Misol:

```http
PATCH /api/v1/employees/7693-shukrulla/
X-Employee-Service-Key: …
Content-Type: application/json

{"surname_latin": "Rahmatoviç", "position_latin": "Bosh mutaxassis"}
```

`200 OK` — yangilangan xodim (4.1). Unda `"position_latin": "Boş mutaxassis"` bo'ladi: eski yozuv o'girilgan.

ES'da lotinchani xodimlar bo'limi ham kiritadi: tahrirlash formasida, «Excelдан тўлиқ импорт» orqali (tabel raqami va
lotincha ustunlar) yoki ma'lumotnomalar oynalarida. Shuning uchun bo'sh lotincha vaqt o'tib to'lishi mumkin (7-bo'lim).

## 7. Sinxronlash va kesh

- Bo'sh `X_latin` doimiy emas: xodimlar bo'limi uni keyinroq kiritadi. «Lotinchasi yo'q» degan holatni abadiy keshlamang.
- Xodimning lotinchasi o'zgarsa, uning `updated_at` maydoni ham yangilanadi:
  - tabelchi API'da `updated_since` filtri bilan faqat o'zgarganlarni oling;
  - `GET /api/v1/employees/` da bunday filtr yo'q: ro'yxatni vaqti-vaqti bilan to'liq yangilang (`no_pagination=true`).
- Sex, bo'lim, toifa va ish tartibida `updated_at` yo'q. Ular kam, shuning uchun ro'yxatini vaqti-vaqti bilan to'liq oling
  (masalan, kuniga bir necha marta yoki sizning ma'lumotnomani ochganda).
- `full_name_latin` va `path_latin` hisoblanadigan maydonlar: ularni saqlasangiz, manbasi (`*_latin`, `name_latin`)
  o'zgarganda qayta oling.

## 8. Kod namunalari

### 8.1 Python (`requests`)

```python
import os

import requests

ES = os.environ['EMPLOYEE_SERVICE_BASE_URL']        # https://192.168.101.6:5000/api/v1
HEADERS = {'X-Employee-Service-Key': os.environ['EMPLOYEE_SERVICE_API_KEY']}
VERIFY = os.environ.get('EMPLOYEE_SERVICE_CA_BUNDLE', True)   # ES sertifikati (API_TIMEKEEPER.md, 9-bo'lim)


def shown(obj, field, latin=True):
    """Lotin tilida: X_latin, bo'sh bo'lsa X. Kirill tilida: X."""
    if obj is None:
        return ''
    return (obj.get(f'{field}_latin') or obj.get(field) or '') if latin else (obj.get(field) or '')


def employee_card(slug, latin=True):
    employee = requests.get(f'{ES}/employees/{slug}/', headers=HEADERS, verify=VERIFY, timeout=10).json()
    return {
        'name': shown(employee, 'full_name', latin),          # full_name_latin tayyor
        'position': shown(employee, 'position', latin),
        'department': shown(employee['department'], 'name', latin),
        'section': shown(employee['section'], 'path', latin),  # path_latin tayyor
    }


# Lotincha (eski yozuvda ham) qidirish:
found = requests.get(f'{ES}/employees/', params={'search': 'Shukrulla', 'no_pagination': 'true'},
                     headers=HEADERS, verify=VERIFY, timeout=10).json()

# Lotinchani yozish (eski yozuv o'giriladi, kirill harfi -> 400):
response = requests.patch(f'{ES}/employees/7693-shukrulla/', json={'first_name_latin': 'Shukrulla'},
                          headers=HEADERS, verify=VERIFY, timeout=10)
if response.status_code == 400:
    errors = response.json()   # {"first_name_latin": ["..."]}
```

### 8.2 JavaScript / TypeScript (sizning serveringizda)

```ts
type Named = Record<string, any> | null | undefined;

// Lotin tilida: X_latin, bo'sh bo'lsa X. Kirill tilida: X.
export function shown(obj: Named, field: string, latin: boolean): string {
  if (!obj) return '';
  return (latin && obj[`${field}_latin`]) || obj[field] || '';
}

const res = await fetch(`${ES}/employees/?${new URLSearchParams({ search: 'Şukrulla', no_pagination: 'true' })}`, {
  headers: { 'X-Employee-Service-Key': process.env.EMPLOYEE_SERVICE_API_KEY! },
});
const employees = await res.json();
const rows = employees.map((e: any) => ({
  name: shown(e, 'full_name', true),
  department: shown(e.department, 'name', true),
  section: shown(e.section, 'path', true),
}));
```

### 8.3 curl

```bash
# xodim (lotincha maydonlari bilan)
curl -s "https://192.168.101.6:5000/api/v1/employees/7693-shukrulla/" -H "X-Employee-Service-Key: $KEY"

# lotincha qidiruv (maxsus harflar URL'da kodlanishi shart)
curl -s -G "https://192.168.101.6:5000/api/v1/employees/" -H "X-Employee-Service-Key: $KEY" \
     --data-urlencode "search=Şukrulla" --data-urlencode "no_pagination=true"

# lotinchani yozish
curl -s -X PATCH "https://192.168.101.6:5000/api/v1/employees/7693-shukrulla/" -H "X-Employee-Service-Key: $KEY" \
     -H 'Content-Type: application/json' -d '{"first_name_latin":"Şukrulla","last_name_latin":"Röziev"}'
```

## 9. Nega ES ma'lumotni avtomatik o'girmaydi

Kirilldan lotinga harfma-harf o'girish ism va familiyada ishonchli emas:

- kirillchadagi xato lotinchaga ham o'tadi: «ўгли» (ғ o'rniga г) → «ögli»;
- odamning rasmiy (pasportdagi) lotincha yozilishi o'girilganidan farq qilishi mumkin.

Shuning uchun ES faqat odam **kiritgan** lotinchani ko'rsatadi, qolganida kirillchasini o'zgartirmay qoldiradi.

Sizning tizimga ham shu tavsiya etiladi:

- O'girgichdan foydalanmang. Lotinchasi yo'q bo'lsa, kirillchasini ko'rsating (1-bo'limdagi qoida).
- Lotinchasi xato bo'lsa, ES'ning xodimlar bo'limiga xabar bering yoki 6-bo'limdagi API orqali tuzating.
- Faqat sayt yorliqlari (`status_label_latin`, `label_latin`) avtomatik o'girilgan: ular ism emas, oddiy so'zlar.
