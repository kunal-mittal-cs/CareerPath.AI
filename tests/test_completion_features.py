"""Regression tests for the completion fixes and user-facing file workflows."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import zipfile

import fitz
from docx import Document
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

from app.main import app
from app.services.resume_document import sanitize_resume_content, resume_blocks
from app.services.resume_export import render_docx, render_pdf
from app.services.storage_paths import resolve_storage_path
import app.routes.interview as interview_routes


class ResumeDocumentTests(unittest.TestCase):
    def test_sanitizer_removes_unsafe_tags_attributes_and_urls(self):
        html = '<h2 onclick="alert(1)">Skills</h2><script>alert(2)</script><a href="javascript:alert(3)">bad link</a>'
        clean = sanitize_resume_content(html)
        self.assertNotIn('onclick', clean)
        self.assertNotIn('<script', clean)
        self.assertNotIn('href="javascript:', clean)
        self.assertIn('<h2>', clean)
        self.assertIn('bad link', clean)

    def test_page_break_is_preserved_for_export(self):
        clean = sanitize_resume_content('<p>Page one</p><hr class="page-break"><p>Page two</p>')
        self.assertIn('data-page-break="true"', clean)
        blocks = resume_blocks(clean)
        self.assertTrue(any(block['type'] == 'pagebreak' for block in blocks))

    def test_pdf_export_is_a_readable_pdf_with_page_break(self):
        html = '<h1>Kunal Mittal</h1><p><a href="https://example.com">Portfolio</a></p><h2>Experience</h2><p>Built reliable data tools.</p><hr class="page-break"><h2>Projects</h2><p>Created a project dashboard.</p>'
        pdf_bytes = render_pdf(html, page_size='A4', margins='normal')
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))
        doc = fitz.open(stream=pdf_bytes, filetype='pdf')
        self.assertEqual(doc.page_count, 2)
        full_text = '\n'.join(page.get_text() for page in doc)
        self.assertIn('Kunal Mittal', full_text)
        self.assertIn('Created a project dashboard', full_text)

    def test_docx_export_is_valid_and_preserves_hyperlink(self):
        html = '<h1>Kunal Mittal</h1><p><a href="https://example.com">Portfolio</a></p><h2>Experience</h2><p>Built reliable data tools.</p>'
        payload = render_docx(html, page_size='Letter', margins='narrow')
        self.assertTrue(payload.startswith(b'PK'))
        document = Document(BytesIO(payload))
        text = '\n'.join(p.text for p in document.paragraphs)
        self.assertIn('Kunal Mittal', text)
        self.assertIn('Portfolio', text)
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            rels = archive.read('word/_rels/document.xml.rels').decode('utf-8')
        self.assertIn('https://example.com', rels)


class PrivateStorageTests(unittest.TestCase):
    def test_path_resolver_rejects_traversal(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / 'owned'
            root.mkdir()
            secret = Path(temp) / 'secret.txt'
            secret.write_text('private', encoding='utf-8')
            self.assertIsNone(resolve_storage_path(root, str(secret)))

    def test_path_resolver_returns_owned_file(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / 'owned'
            root.mkdir()
            audio = root / 'answer.webm'
            audio.write_bytes(b'webm-test')
            self.assertEqual(resolve_storage_path(root, str(audio)), audio.resolve())


class WebSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, follow_redirects=False)

    def test_public_pages_render_without_database_session(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        self.assertEqual(self.client.get('/login').status_code, 200)
        self.assertEqual(self.client.get('/register').status_code, 200)

    def test_dashboard_is_protected(self):
        response = self.client.get('/dashboard')
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers.get('location'), '/login')

    def test_cross_origin_write_is_rejected(self):
        response = self.client.post('/logout', headers={'Origin': 'https://attacker.invalid'})
        self.assertEqual(response.status_code, 403)

    def test_all_templates_compile(self):
        env = Environment(loader=FileSystemLoader('app/templates'))
        for path in Path('app/templates').rglob('*.html'):
            with self.subTest(template=str(path)):
                env.get_template(path.relative_to('app/templates').as_posix())

    def test_recording_playback_and_download_require_owned_attempt(self):
        with TemporaryDirectory() as temp:
            storage = Path(temp)
            folder = storage / 'user' / 'attempt'
            folder.mkdir(parents=True)
            audio = folder / 'question_1.webm'
            audio.write_bytes(b'fake-webm-payload')
            user = {'_id': 'user'}
            attempt = {
                '_id': 'attempt',
                'user_id': 'user',
                'interview': {
                    'questions': [{'question': 'Tell me about a project.'}],
                    'recordings': {'0': {'storage_path': str(audio), 'content_type': 'audio/webm'}},
                },
            }
            with patch.object(interview_routes, 'INTERVIEW_STORAGE', storage), \
                 patch.object(interview_routes, 'get_current_user', return_value=user), \
                 patch.object(interview_routes, 'get_owned_attempt', return_value=attempt):
                play = self.client.get('/interview/attempt/recording/0')
                self.assertEqual(play.status_code, 200)
                self.assertEqual(play.content, b'fake-webm-payload')
                self.assertIn('inline', play.headers.get('content-disposition', ''))
                download = self.client.get('/interview/attempt/recording/0?download=true')
                self.assertEqual(download.status_code, 200)
                self.assertIn('attachment', download.headers.get('content-disposition', ''))
                self.assertEqual(download.headers.get('cache-control'), 'private, no-store')

    def test_recording_access_requires_login(self):
        with patch.object(interview_routes, 'get_current_user', return_value=None):
            response = self.client.get('/interview/attempt/recording/0')
        self.assertEqual(response.status_code, 401)


if __name__ == '__main__':
    unittest.main()
