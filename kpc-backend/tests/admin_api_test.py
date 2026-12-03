import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from keyphrase_curation import config
from keyphrase_curation.api import admin as admin_api
from keyphrase_curation.api import user as user_api
from keyphrase_curation.model.database import \
    ensure_database, read_attributions
from keyphrase_curation.model.user_admin import Attributions
from keyphrase_curation.model.user_attribution import UserAttribution
from keyphrase_curation.util.security import create_access_token

from tests.manage_users_test import CLUSTER_IDS_LENGTH, write_dataset

app = FastAPI()
app.include_router(admin_api.router, prefix='/admin')
app.include_router(user_api.router, prefix='/users')


def token(user):
    return {'Authorization': 'Bearer ' + create_access_token(
        {'sub': user}, timedelta(minutes=5))}


class TestAdminApi(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dataset_path = Path(tmp.name)
        self.database_filepath = self.dataset_path / 'kpc.db'
        write_dataset(self.dataset_path)
        ensure_database(self.database_filepath)
        with Attributions(self.dataset_path, self.database_filepath,
                          CLUSTER_IDS_LENGTH) as attributions:
            attributions.add_user('chefe', 'chefe-password', admin=True)
            attributions.add_user('maria', 'maria-password')
            attributions.create_blank_file(
                attributions.assign('maria', 'topic_a'))
            attributions.save()
        config_patch = mock.patch.dict(config, {
            'dataset_path': str(self.dataset_path),
            'database_filepath': str(self.database_filepath),
            'cluster_ids_length': CLUSTER_IDS_LENGTH})
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.client = TestClient(app)

    def model(self):
        return UserAttribution(str(self.database_filepath))

    def test_only_admins(self):
        self.assertEqual(self.client.get('/admin/users').status_code, 401)
        response = self.client.get('/admin/users', headers=token('maria'))
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            '/admin/users', headers=token('maria'),
            json={'username': 'intruso', 'password': 'intruso-password'})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('intruso', self.model().get_users())

    def test_login_and_whoami_tell_admins(self):
        response = self.client.post('/users/login', data={
            'username': 'chefe', 'password': 'chefe-password'})
        self.assertTrue(response.json()['is_admin'])
        response = self.client.post('/users/login', data={
            'username': 'maria', 'password': 'maria-password'})
        self.assertFalse(response.json()['is_admin'])
        response = self.client.get('/users/whoami', headers=token('chefe'))
        self.assertEqual(response.json(),
                         {'username': 'chefe', 'is_admin': True})

    def test_lists(self):
        users = self.client.get('/admin/users', headers=token('chefe'))
        self.assertEqual(users.status_code, 200)
        by_name = {u['username']: u for u in users.json()['users']}
        self.assertTrue(by_name['chefe']['is_admin'])
        self.assertEqual(by_name['maria']['annotator_topics'], ['topic_a'])
        topics = self.client.get('/admin/topics', headers=token('chefe'))
        self.assertEqual(
            [(t['name'], t['has_embeddings']) for t in topics.json()['topics']],
            [('topic_a', True), ('topic_b', True), ('topic_c', False)])

    def test_create_assign_adjudicate_and_reset(self):
        headers = token('chefe')
        response = self.client.post('/admin/users', headers=headers, json={
            'username': 'joao', 'topics': ['topic_a', 'topic_b']})
        self.assertEqual(response.status_code, 200)
        generated = response.json()['generated_password']
        self.assertGreaterEqual(len(generated), 12)
        self.assertTrue(self.model().validate_password('joao', generated))
        self.assertEqual(self.model().get_topics('joao'),
                         ['topic_a', 'topic_b'])
        with open(self.dataset_path / 'annotations/joao/topic_b.json') as f:
            self.assertEqual(len(json.load(f)['clusters']),
                             CLUSTER_IDS_LENGTH)

        response = self.client.post('/admin/users', headers=headers, json={
            'username': 'ana', 'password': 'ana-password-1'})
        self.assertIsNone(response.json()['generated_password'])
        self.assertTrue(self.model().validate_password('ana', 'ana-password-1'))

        response = self.client.post(
            '/admin/users/maria/topics', headers=headers,
            json={'topics': ['topic_b']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.model().get_topics('maria'),
                         ['topic_a', 'topic_b'])

        response = self.client.post(
            '/admin/users/ana/adjudications', headers=headers,
            json={'topic': 'topic_a', 'annotators': ['maria', 'joao']})
        self.assertEqual(response.status_code, 200)
        model = self.model()
        self.assertEqual(model.get_annotation_profile('ana', 'topic_a'),
                         'adjudicator')
        self.assertEqual(
            model.get_annotation_files('ana', 'topic_a')['sources'],
            ['annotations/maria/topic_a.kpc', 'annotations/joao/topic_a.kpc'])
        self.assertTrue(
            (self.dataset_path / 'annotations/ana/topic_a.json').exists())
        with open(self.dataset_path / 'annotations/attributions.json') as f:
            mapping = json.load(f)
        self.assertEqual(sorted(mapping), ['ana', 'joao', 'maria'])
        self.assertEqual(mapping['ana']['topic_a']['profile'], 'adjudicator')

        response = self.client.post(
            '/admin/users/maria/password', headers=headers, json={})
        new_password = response.json()['generated_password']
        self.assertTrue(self.model().validate_password('maria', new_password))
        self.assertFalse(
            self.model().validate_password('maria', 'maria-password'))
        response = self.client.post(
            '/admin/users/maria/password', headers=headers,
            json={'password': 'maria-password-2'})
        self.assertIsNone(response.json()['generated_password'])
        self.assertTrue(
            self.model().validate_password('maria', 'maria-password-2'))

    def test_invalid_changes_answer_400_and_change_nothing(self):
        headers = token('chefe')
        before = read_attributions(self.database_filepath)
        mapping_filepath = self.dataset_path / 'annotations/attributions.json'
        mapping_before = mapping_filepath.read_bytes()
        invalid = [
            ('/admin/users', {'username': 'Maria Silva'}),
            ('/admin/users', {'username': 'maria'}),
            ('/admin/users', {'username': 'pedro', 'password': 'curta'}),
            ('/admin/users', {'username': 'pedro', 'topics': ['topic_c']}),
            ('/admin/users/maria/topics', {'topics': ['topic_a']}),
            ('/admin/users/maria/topics', {'topics': []}),
            ('/admin/users/nobody/topics', {'topics': ['topic_b']}),
            ('/admin/users/chefe/adjudications',
             {'topic': 'topic_a', 'annotators': ['maria', 'maria']}),
            ('/admin/users/chefe/adjudications',
             {'topic': 'topic_b', 'annotators': ['maria', 'chefe']}),
            ('/admin/users/maria/password', {'password': 'curta'}),
            ('/admin/users/nobody/password', {}),
        ]
        for path, body in invalid:
            response = self.client.post(path, headers=headers, json=body)
            self.assertEqual(response.status_code, 400, (path, body))
            self.assertTrue(response.json()['detail'])
        self.assertEqual(read_attributions(self.database_filepath), before)
        self.assertEqual(mapping_filepath.read_bytes(), mapping_before)
        self.assertFalse((self.dataset_path / 'annotations/pedro').exists())


if __name__ == '__main__':
    unittest.main()
