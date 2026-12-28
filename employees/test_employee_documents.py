"""Ходим ҳужжатлари: паспорт (битта PDF) ва дипломлар (бир нечта PDF)."""
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings

from .models import Employee, EmployeeDocument, ROLE_ADMIN, ROLE_HR, ROLE_USER, UserProfile

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


def pdf(name='hujjat.pdf', content=PDF):
    return SimpleUploadedFile(name, content, content_type='application/pdf')


class DocumentsTestCase(TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='es-docs-')
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        override = override_settings(PRIVATE_MEDIA_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)
        self.employee = Employee.objects.create(first_name='Олим', last_name='Каримов', tabel_number='D-1')
        self.url = f'/api/template/employees/{self.employee.pk}/documents/'
        self.admin = self.login('doc_admin', ROLE_ADMIN)

    def login(self, username, role):
        user = User.objects.create_user(username=username, password='Secret-Password-1')
        UserProfile.objects.create(user=user, role=role, face_id_login_enabled=False)
        client = Client()
        client.force_login(user)
        return client

    def upload(self, kind, file=None, client=None):
        with self.captureOnCommitCallbacks(execute=True):
            return (client or self.admin).post(self.url, {'kind': kind, 'file': file or pdf()})

    def files(self):
        return [path for path in Path(self.root).rglob('*') if path.is_file()]


class UploadTests(DocumentsTestCase):
    def test_several_diplomas_are_kept_and_open_with_their_own_names(self):
        for name in ('Диплом 1.pdf', 'Диплом 2.PDF', 'Диплом 1.pdf'):
            response = self.upload('diploma', pdf(name))
            self.assertEqual(response.status_code, 201, response.content)

        names = list(self.employee.documents.values_list('original_name', flat=True))
        self.assertEqual(names, ['Диплом 1.pdf', 'Диплом 2.PDF', 'Диплом 1.pdf'])
        self.assertEqual(len(self.files()), 3)

        data = response.json()['data']
        opened = self.admin.get(data['url'])
        self.assertEqual(b''.join(opened.streaming_content), PDF)
        self.assertEqual(opened['Content-Type'], 'application/pdf')
        self.assertTrue(opened['Content-Disposition'].startswith('inline'))
        self.assertIn("filename*=utf-8''", opened['Content-Disposition'])
        self.assertEqual(opened['Cache-Control'], 'private, no-store')
        self.assertEqual(opened['X-Content-Type-Options'], 'nosniff')

    def test_a_new_passport_replaces_the_old_one_with_its_file(self):
        self.upload('passport', pdf('eski.pdf'))
        old_path = Path(self.employee.documents.get().file.path)
        self.assertEqual(self.upload('passport', pdf('yangi.pdf')).status_code, 201)

        document = self.employee.documents.get()
        self.assertEqual((document.original_name, document.uploaded_by_username), ('yangi.pdf', 'doc_admin'))
        self.assertFalse(old_path.exists())
        self.assertEqual(self.files(), [Path(document.file.path)])

    def test_a_failed_replacement_keeps_the_old_passport_and_leaves_no_stray_file(self):
        self.upload('passport', pdf('eski.pdf'))
        old = self.employee.documents.get()
        self.admin.raise_request_exception = False
        real_save = EmployeeDocument.save

        def save_then_fail(document, *args, **kwargs):
            real_save(document, *args, **kwargs)
            raise IntegrityError('boom')

        with patch.object(EmployeeDocument, 'save', save_then_fail):
            self.assertEqual(self.upload('passport', pdf('yangi.pdf')).status_code, 500)
        self.assertEqual(self.employee.documents.get(), old)
        self.assertEqual(self.files(), [Path(old.file.path)])

    def test_the_database_allows_only_one_passport(self):
        EmployeeDocument.objects.create(employee=self.employee, kind='passport', original_name='a.pdf', file='a.pdf')
        with self.assertRaises(IntegrityError), transaction.atomic():
            EmployeeDocument.objects.create(employee=self.employee, kind='passport', original_name='b.pdf', file='b.pdf')

    def test_only_real_pdf_files_of_a_known_kind_are_accepted(self):
        cases = [
            ('diploma', pdf('sahifa.pdf', b'<html><script>alert(1)</script></html>'), 'Фақат PDF'),
            ('diploma', pdf('sahifa.html'), 'Фақат PDF'),
            ('diploma', pdf('bosh.pdf', b''), 'бўш'),
            ('boshqa', pdf(), 'Ҳужжат тури'),
        ]
        for kind, file, message in cases:
            with self.subTest(kind=kind, name=file.name):
                response = self.upload(kind, file)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.content.decode())
        self.assertEqual(self.admin.post(self.url, {'kind': 'diploma'}).status_code, 400)
        self.assertEqual(self.files(), [])

    def test_size_and_count_limits(self):
        with override_settings(EMPLOYEE_DOCUMENT_MAX_MB=0):
            self.assertIn('жуда катта', self.upload('diploma').content.decode())
        with override_settings(EMPLOYEE_DIPLOMA_LIMIT=1):
            self.assertEqual(self.upload('diploma').status_code, 201)
            self.assertIn('1 тагача', self.upload('diploma').content.decode())
            self.assertEqual(self.upload('passport').status_code, 201)   # чегара фақат дипломларга
        self.assertEqual(len(self.files()), 2)

    def test_the_upload_limit_fits_into_the_nginx_body_limit(self):
        for name in ('nginx.conf', 'nginx.standalone.conf'):
            conf = (Path(settings.BASE_DIR) / name).read_text(encoding='utf-8')
            self.assertIn('client_max_body_size 30M', conf)
        self.assertLess(settings.EMPLOYEE_DOCUMENT_MAX_MB, 30)


class DeleteTests(DocumentsTestCase):
    def test_deleting_a_document_removes_its_file(self):
        self.upload('diploma')
        url = self.upload('diploma').json()['data']['url']
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.admin.delete(url).status_code, 200)
        self.assertEqual(self.employee.documents.count(), 1)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.admin.get(url).status_code, 404)

    def test_deleting_the_employee_removes_all_files(self):
        self.upload('passport')
        self.upload('diploma')
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.admin.delete(f'/api/template/employees/{self.employee.pk}/').status_code, 204)
        self.assertEqual(self.files(), [])


class AccessTests(DocumentsTestCase):
    def test_hr_can_upload_open_and_delete(self):
        hr = self.login('doc_hr', ROLE_HR)
        url = self.upload('passport', client=hr).json()['data']['url']
        self.assertEqual(hr.get(url).status_code, 200)
        self.assertEqual(hr.delete(url).status_code, 200)

    def test_plain_users_strangers_and_service_keys_get_nothing(self):
        url = self.upload('passport').json()['data']['url']
        plain = self.login('doc_user', ROLE_USER)
        self.employee.user = User.objects.get(username='doc_user')
        self.employee.save()

        with override_settings(EMPLOYEE_SERVICE_API_KEYS=['k' * 40]):
            for client, headers in ((plain, {}), (Client(), {}), (Client(), {'HTTP_X_EMPLOYEE_SERVICE_KEY': 'k' * 40})):
                for response in (client.get(url, **headers), client.delete(url, **headers),
                                 client.post(self.url, {'kind': 'diploma', 'file': pdf()}, **headers)):
                    self.assertIn(response.status_code, (401, 403))
        self.assertEqual(self.employee.documents.count(), 1)

        own_card = plain.get(f'/employees/{self.employee.slug}/').content.decode()
        self.assertNotIn('id="employeeDocuments"', own_card)
        self.assertNotIn('employee-documents-data"', own_card)

    def test_a_document_opens_only_through_its_own_employee(self):
        url = self.upload('passport').json()['data']['url']
        other = Employee.objects.create(first_name='A', last_name='B', tabel_number='D-2')
        self.assertEqual(self.admin.get(url.replace(f'/{self.employee.pk}/', f'/{other.pk}/', 1)).status_code, 404)

    def test_files_are_outside_media_and_private_on_disk(self):
        media, private = Path(settings.BASE_DIR) / 'media', Path(settings.BASE_DIR) / 'private_media'
        self.assertNotIn(media, [private, *private.parents])
        for name in ('.gitignore', '.dockerignore'):
            self.assertIn('private_media', (Path(settings.BASE_DIR) / name).read_text(encoding='utf-8'))

        self.upload('passport', pdf('AA1234567.pdf'))
        document = self.employee.documents.get()
        self.assertNotIn('AA1234567', document.file.name)
        self.assertEqual(os.stat(document.file.path).st_mode & 0o077, 0)
        self.assertEqual(Client().get(f'/media/{document.file.name}').status_code, 404)
        with self.assertRaises(ValueError):
            document.file.url


class PageTests(DocumentsTestCase):
    def test_edit_page_has_both_uploads_and_view_page_only_the_lists(self):
        self.upload('diploma', pdf('</script><b>.pdf'))
        edit = self.admin.get(f'/employees/{self.employee.slug}/edit/').content.decode()
        view = self.admin.get(f'/employees/{self.employee.slug}/').content.decode()

        self.assertLess(edit.index('id="passportFile"'), edit.index('id="diplomaFile"'))
        self.assertRegex(edit, r'id="diplomaFile"[^>]* multiple')
        self.assertNotRegex(edit, r'id="passportFile"[^>]* multiple')
        for html in (edit, view):
            self.assertIn('id="passportList"', html)
            self.assertIn('id="diplomaList"', html)
            self.assertIn('id="employee-documents-data"', html)
            self.assertNotIn('</script><b>.pdf', html)
        self.assertNotIn('type="file" id="passportFile"', view)
        self.assertNotIn('type="file" id="diplomaFile"', view)

    def test_create_page_has_the_uploads_and_the_api_returns_the_id_they_need(self):
        html = self.admin.get('/employees/create/').content.decode()
        self.assertIn('id="passportFile"', html)
        self.assertRegex(html, r'id="diplomaFile"[^>]* multiple')
        self.assertIn('"documents": []', html)

        created = self.admin.post('/api/employees/', {
            'first_name': 'Янги', 'last_name': 'Ходим', 'tabel_number': 'D-9', 'gender': 'M', 'is_active': 'true',
        })
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.json()['id'], Employee.objects.get(tabel_number='D-9').pk)
        response = self.admin.post(f"/api/template/employees/{created.json()['id']}/documents/", {'kind': 'passport', 'file': pdf()})
        self.assertEqual(response.status_code, 201)

    def test_a_plain_user_cannot_open_the_create_page(self):
        self.assertEqual(self.login('doc_user', ROLE_USER).get('/employees/create/').status_code, 302)
