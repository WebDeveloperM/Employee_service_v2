"""Ходим ҳужжатлари (паспорт, дипломлар — PDF) сақланадиган ёпиқ жой: settings.PRIVATE_MEDIA_ROOT.

MEDIA_ROOT эмас: /media/ стандарт ҳолатда киришсиз очилади (MEDIA_REQUIRE_AUTH=false, TB фотоларни тўғридан-тўғри
кўрсатади), nginx ҳам ./media ни кўради. Бу папка эса nginx'га уланмаган ва файлнинг очиқ манзили йўқ — уни фақат
document_views.py администратор ва HR га беради.
"""
import os
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateDocumentStorage(FileSystemStorage):
    """Жойи ҳар сафар settings'дан ўқилади (миграцияга сервердаги йўл ёзилмайди, тестлар уни алмаштира олади)."""

    def __init__(self):
        # Паспорт нусхаси: файлни фақат сервис ишлаётган фойдаланувчи ўқий олади.
        super().__init__(file_permissions_mode=0o600, directory_permissions_mode=0o700)

    @property
    def base_location(self):
        return settings.PRIVATE_MEDIA_ROOT

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        raise ValueError('Ходим ҳужжатининг очиқ манзили йўқ: у document_views.py орқали берилади.')


def employee_document_path(instance, filename):
    """Дискдаги ном тасодифий: файл номидаги шахсий маълумот (Ф.И.Ш., паспорт рақами) йўлда қолмайди."""
    return f'employee_documents/{instance.employee_id}/{uuid.uuid4().hex}.pdf'
