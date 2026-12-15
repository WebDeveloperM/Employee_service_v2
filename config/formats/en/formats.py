# Date/time display formats for LANGUAGE_CODE "en-us" (FORMAT_MODULE_PATH in settings.py).
# Django's English defaults print month names ("Dec. 15, 2026, 9:40 a.m.") in the admin panel; numeric formats
# read the same in Uzbek Cyrillic and Latin. The site's own pages always pass an explicit format to |date.
DATE_FORMAT = 'd.m.Y'
DATETIME_FORMAT = 'd.m.Y H:i'
TIME_FORMAT = 'H:i'
SHORT_DATE_FORMAT = 'd.m.Y'
SHORT_DATETIME_FORMAT = 'd.m.Y H:i'
