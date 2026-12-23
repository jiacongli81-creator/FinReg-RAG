"""Authorization and safe model switching without contacting model services."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import model_control, auth_store
from app.main import app


class ModelControlTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(dir='data')
        self.original_path = model_control.PATH
        self.original_auth_path = auth_store.PATH
        self.original_auth_backend = auth_store.AUTH_BACKEND
        model_control.PATH = Path(self.folder.name) / 'control.db'
        auth_store.PATH = Path(self.folder.name) / 'auth.db'
        auth_store.AUTH_BACKEND = 'sqlite'
        model_control.init_control()
        model_control.create_user('member', 'member-password-123', 'user')
        model_control.create_user('manager', 'manager-password-123', 'admin')
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        model_control.PATH = self.original_path
        auth_store.PATH = self.original_auth_path
        auth_store.AUTH_BACKEND = self.original_auth_backend
        self.folder.cleanup()

    def test_only_admin_can_register_or_activate(self):
        payload = {'kind': 'llm', 'provider': 'mock', 'name': 'test-mock'}
        self.assertEqual(self.client.post('/admin/models', json=payload).status_code, 401)
        self.client.post('/auth/login', json={'username': 'member', 'password': 'member-password-123'})
        self.assertEqual(self.client.post('/admin/models', json=payload).status_code, 403)
        self.client.post('/auth/login', json={'username': 'manager', 'password': 'manager-password-123'})
        created = self.client.post('/admin/models', json=payload)
        self.assertEqual(created.status_code, 200)
        switched = self.client.post(f"/admin/models/{created.json()['id']}/activate")
        self.assertEqual(switched.status_code, 200)
        self.assertEqual(model_control.active('llm')['name'], 'test-mock')
        self.client.post('/auth/logout')
        self.assertEqual(self.client.get('/admin/models').status_code, 401)

    def test_workbench_requires_login_and_identifies_role(self):
        self.assertEqual(self.client.get('/test', follow_redirects=False).status_code, 303)
        self.assertEqual(self.client.get('/documents').status_code, 401)
        self.assertEqual(self.client.get('/login').status_code, 200)
        self.client.post('/auth/login', json={'username': 'member', 'password': 'member-password-123'})
        self.assertEqual(self.client.get('/auth/me').json()['role'], 'user')
        self.assertEqual(self.client.get('/test').status_code, 200)
        self.assertEqual(self.client.get('/admin-ui', follow_redirects=False).status_code, 303)

    def test_embedding_failure_keeps_old_model_and_vectors(self):
        target = model_control.register('embedding', 'hash', 'next-hash')
        original = model_control.active('embedding')['id']
        row = {'id': 'one', 'content': 'text', 'embedding': '[1, 0]',
               'document_id': 'doc', 'validity': 'valid'}
        with patch('app.db.get_chunks', return_value=[row]), \
             patch('app.services.embeddings.embed_with', side_effect=RuntimeError('unavailable')), \
             patch('app.db.update_chunk_embeddings') as update:
            with self.assertRaises(RuntimeError):
                model_control.switch_embedding(target['id'], 'manager')
            update.assert_not_called()
        self.assertEqual(model_control.active('embedding')['id'], original)

    def test_embedding_switch_rebuilds_before_activation(self):
        target = model_control.register('embedding', 'hash', 'next-hash')
        row = {'id': 'one', 'content': 'text', 'embedding': '[1, 0]',
               'document_id': 'doc', 'validity': 'valid'}
        observed = []
        def update(vectors):
            observed.append((vectors, model_control.active('embedding')['id']))
        with patch('app.db.get_chunks', return_value=[row]), \
             patch('app.services.embeddings.embed_with', return_value=[0.0, 1.0]), \
             patch('app.db.update_chunk_embeddings', side_effect=update):
            model_control.switch_embedding(target['id'], 'manager')
        self.assertEqual(observed[0][0], {'one': [0.0, 1.0]})
        self.assertNotEqual(observed[0][1], target['id'])
        self.assertEqual(model_control.active('embedding')['id'], target['id'])


if __name__ == '__main__':
    unittest.main()
