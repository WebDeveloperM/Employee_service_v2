"""Ходим карточкасидаги ҳужжатлар: паспорт (битта PDF, янгиси эскисини алмаштиради) ва дипломлар (бир нечта PDF).

Фақат администратор ва HR. Сервис калити (TB, docflow) ва оддий ходим бу файлларни олмайди.
"""
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import audit
from .models import DOCUMENT_DIPLOMA, DOCUMENT_KIND_CHOICES, DOCUMENT_PASSPORT, Employee, EmployeeDocument
from .permissions import IsAdminOrHrRole
from .security import client_ip, security_log

PDF_SIGNATURE = b'%PDF-'
PDF_SIGNATURE_WINDOW = 1024   # баъзи сканерлар сарлавҳадан олдин бир неча байт ёзади, PDF ўқувчилар буни қабул қилади


def document_payload(document):
    return {
        'id': document.pk,
        'kind': document.kind,
        'name': document.original_name,
        'size': document.size,
        'url': f'/api/template/employees/{document.employee_id}/documents/{document.pk}/',
    }


def employee_documents_payload(employee=None):
    """Ходим саҳифаси учун: мавжуд ҳужжатлар ва чегаралар (браузер файлни юборишдан олдин текширади).
    employee берилмаса — янги ходим саҳифаси, ҳужжатлар ҳали йўқ."""
    return {
        'documents': [document_payload(document) for document in employee.documents.all()] if employee else [],
        'max_mb': settings.EMPLOYEE_DOCUMENT_MAX_MB,
        'max_diplomas': settings.EMPLOYEE_DIPLOMA_LIMIT,
    }


def clean_pdf(uploaded):
    """Кенгайтма ва мазмунни текширади: PDF деб номланган бошқа файл (HTML, расм) сақланмайди."""
    if uploaded is None:
        raise ValidationError({'file': ['PDF файлни танланг.']})
    if not uploaded.size:
        raise ValidationError({'file': ['Файл бўш.']})
    if uploaded.size > settings.EMPLOYEE_DOCUMENT_MAX_MB * 1024 * 1024:
        raise ValidationError({'file': [f'Файл жуда катта: {settings.EMPLOYEE_DOCUMENT_MAX_MB} MB дан ошмаслиги керак.']})
    head = uploaded.read(PDF_SIGNATURE_WINDOW)
    uploaded.seek(0)
    if not uploaded.name.lower().endswith('.pdf') or PDF_SIGNATURE not in head:
        raise ValidationError({'file': ['Фақат PDF файл юклаш мумкин.']})
    return uploaded


def log_document(action, request, document):
    security_log.info('employee document %s: employee=%s kind=%s document=%s username=%r ip=%s',
                      action, document.employee_id, document.kind, document.pk, request.user.get_username(), client_ip(request))


class EmployeeDocumentListTemplateView(APIView):
    permission_classes = [IsAuthenticated, IsAdminOrHrRole]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk, *args, **kwargs):
        kind = request.data.get('kind')
        if kind not in dict(DOCUMENT_KIND_CHOICES):
            raise ValidationError({'kind': ['Ҳужжат тури нотўғри.']})
        uploaded = clean_pdf(request.FILES.get('file'))

        document = None
        try:
            with transaction.atomic():
                # Ходим қатори қулфланади: бир вақтда келган икки сўров иккита паспорт ёки ортиқча диплом қўшмасин.
                employee = get_object_or_404(Employee.objects.select_for_update().filter(is_deleted=False), pk=pk)
                existing = EmployeeDocument.objects.filter(employee=employee, kind=kind)
                if kind == DOCUMENT_PASSPORT:
                    existing.delete()   # файли транзакция муваффақиятли тугагандан кейин ўчади (models.py)
                elif kind == DOCUMENT_DIPLOMA and existing.count() >= settings.EMPLOYEE_DIPLOMA_LIMIT:
                    raise ValidationError({'file': [f'Битта ходимга {settings.EMPLOYEE_DIPLOMA_LIMIT} тагача диплом юклаш мумкин.']})
                document = EmployeeDocument(
                    employee=employee, kind=kind, original_name=uploaded.name[-255:], size=uploaded.size,
                    uploaded_by_username=request.user.get_username(), file=uploaded,
                )
                document.save()
        except Exception:
            # Ёзув сақланмади: дискка ёзиб улгурилган файл эгасиз қолмасин.
            if document is not None and document.file and document.file._committed:
                document.file.storage.delete(document.file.name)
            raise

        log_document('uploaded', request, document)
        return Response({
            'success': True,
            'message': 'Ҳужжат юкланди',
            'data': document_payload(document),
        }, status=status.HTTP_201_CREATED)


class EmployeeDocumentDetailTemplateView(APIView):
    permission_classes = [IsAuthenticated, IsAdminOrHrRole]

    def get_document(self, pk, document_id, *, archived=False):
        visible = Q(employee__is_deleted=False)
        if archived:
            visible |= Q(employee__archive_record__isnull=False)
        return get_object_or_404(EmployeeDocument.objects.filter(visible, employee_id=pk), pk=document_id)

    def get(self, request, pk, document_id, *args, **kwargs):
        document = self.get_document(pk, document_id, archived=True)   # архивда ҳужжатни очиш мумкин, ўчириш — йўқ
        try:
            content = document.file.open('rb')
        except FileNotFoundError:
            raise Http404
        log_document('opened', request, document)
        audit.record('open', 'employee', document.employee_id, audit.object_name(document.employee), [
            audit.change(f'Ҳужжат: {document.get_kind_display()}', '', document.original_name),
        ], request=request)
        response = FileResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = content_disposition_header(False, document.original_name)
        response['Cache-Control'] = 'private, no-store'   # умумий компьютерда паспорт браузер кешида қолмасин
        response['X-Content-Type-Options'] = 'nosniff'
        return response

    def delete(self, request, pk, document_id, *args, **kwargs):
        document = self.get_document(pk, document_id)
        log_document('deleted', request, document)
        document.delete()
        return Response({'success': True, 'message': 'Ҳужжат ўчирилди'})
