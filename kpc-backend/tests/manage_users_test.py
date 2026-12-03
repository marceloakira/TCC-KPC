import contextlib
import copy
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tomli

from keyphrase_curation import config
from keyphrase_curation.model import database
from keyphrase_curation.model import user_admin as manage_users
from keyphrase_curation.model.user_attribution import UserAttribution

CLUSTER_IDS_LENGTH = 33
SCRIPT_PATH = Path(os.getcwd()) / 'scripts' / 'manage_users.py'


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


manage_users_cli = load_script('manage_users_cli', SCRIPT_PATH)
agreement_report = load_script(
    'agreement_report', SCRIPT_PATH.with_name('agreement_report.py'))

# the old attributions file, with the shapes found in the datasets
OLD_ATTRIBUTIONS = '''
[admin] # admin profile
password = "hash-admin"

[chefe]
password = "hash-chefe"
role = "admin"

[maria]
password = "hash-maria"

[maria.attributions]
[maria.attributions.topic_a]
profile = "annotator"
annotation_files.source = "keyphrases/curated/topic_a.kpc"
annotation_files.target = "annotations/maria/topic_a.kpc"
annotation_status = "started"
annotation_task = "keyphrase_clustering"

[joao]
password = "hash-joao"

[joao.attributions.topic_a]
profile = "annotator"
annotation_files.source = "keyphrases/curated/topic_a.kpc"
annotation_files.target = "annotations/joao/topic_a.kpc"

[ana]
password = "hash-ana"

[ana.attributions]
[ana.attributions.topic_a]
profile = "adjudicator"
annotation_files.sources = [
    "annotations/maria/topic_a.kpc",
    "annotations/joao/topic_a.kpc"
]
annotation_files.target = "annotations/ana/topic_a.kpc"
annotation_status = "assigned"
annotation_task = "keyphrase_clustering"
'''


def write_dataset(dataset_path):
    '''Two topics with embeddings (both TSV header spellings) and one
    without embeddings'''
    collected = dataset_path / 'keyphrases' / 'collected'
    embeddings = dataset_path / 'keyphrases' / 'embeddings'
    collected.mkdir(parents=True)
    embeddings.mkdir(parents=True)
    (collected / 'topic_a.tsv').write_bytes(
        b'collected_from\tkeyphrase\r\n'
        b'chatgpt_pro\tFirst keyphrase\r\n'
        b'chatgpt_con\tSecond keyphrase\r\n')
    (collected / 'topic_b.tsv').write_bytes(
        b'id\tcolected_from\tkeyphrase\r\n'
        b'1\tchatgpt_pro\tAnother one\r\n')
    (collected / 'topic_c.tsv').write_bytes(
        b'collected_from\tkeyphrase\r\nchatgpt_pro\tNo embeddings\r\n')
    for topic in ('topic_a', 'topic_b'):
        (embeddings / f'{topic}.pkl').write_bytes(b'')


def toml_as_loaded(toml_data):
    '''The attributions file as the database gives it back: every user has
    "attributions" and every attribution a status and a task'''
    data = copy.deepcopy(toml_data)
    for user in data.values():
        for attribution in user.setdefault('attributions', {}).values():
            attribution.setdefault(
                'annotation_status', database.DEFAULT_STATUS)
            attribution.setdefault('annotation_task', database.DEFAULT_TASK)
    return data


class TestManageUsers(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        # cleanups run last in, first out: the database is closed before
        # the folder is removed (Windows does not remove open files)
        self.addCleanup(tmp.cleanup)
        self.dataset_path = Path(tmp.name)
        self.database_filepath = self.dataset_path / 'kpc.db'
        self.attributions_filepath = self.dataset_path / 'attributions.toml'
        write_dataset(self.dataset_path)

    def create_database(self, old_attributions=None):
        if old_attributions is not None:
            self.attributions_filepath.write_text(
                old_attributions, encoding='utf-8')
        return database.ensure_database(
            self.database_filepath, self.attributions_filepath)

    def attributions(self):
        if not self.database_filepath.exists():
            self.create_database()
        attributions = manage_users.Attributions(
            self.dataset_path, self.database_filepath, CLUSTER_IDS_LENGTH)
        self.addCleanup(attributions.close)
        return attributions

    def model(self):
        return UserAttribution(str(self.database_filepath))

    def saved(self):
        return database.read_attributions(self.database_filepath)

    def add_annotator(self, user, topics, password='first-password'):
        attributions = self.attributions()
        attributions.add_user(user, password)
        for topic in topics:
            attributions.create_blank_file(attributions.assign(user, topic))
        attributions.save()

    def test_add_user_with_topics(self):
        self.add_annotator('maria', ['topic_a', 'topic_b'])

        # the backend reads the new attributions
        model = self.model()
        self.assertEqual(model.get_topics('maria'), ['topic_a', 'topic_b'])
        self.assertEqual(model.get_annotation_profile('maria', 'topic_a'),
                         'annotator')
        self.assertEqual(
            model.get_annotation_files('maria', 'topic_a')['target'],
            'annotations/maria/topic_a.kpc')
        self.assertTrue(model.validate_password('maria', 'first-password'))
        self.assertFalse(model.validate_password('maria', 'wrong-password'))

        with open(self.dataset_path / 'annotations/maria/topic_a.json') as f:
            data = json.load(f)
        self.assertEqual(data['keyphrases'], {
            '1': {'keyphrase': 'First keyphrase',
                  'collected_from': 'chatgpt_pro'},
            '2': {'keyphrase': 'Second keyphrase',
                  'collected_from': 'chatgpt_con'}})
        self.assertEqual(len(data['clusters']), CLUSTER_IDS_LENGTH)
        self.assertTrue(all(
            cluster['keyphrases'] == [] for cluster in
            data['clusters'].values()))

        with open(self.dataset_path / 'annotations/maria/topic_b.json') as f:
            data = json.load(f)
        self.assertEqual(data['keyphrases']['1']['collected_from'],
                         'chatgpt_pro')

    def test_invalid_commands_change_nothing(self):
        self.add_annotator('maria', ['topic_a'])
        before = self.saved()
        attributions = self.attributions()
        invalid = [
            lambda: attributions.add_user('maria', 'other-password'),
            lambda: attributions.add_user('Maria Silva', 'other-password'),
            lambda: attributions.assign('maria', 'topic_a'),
            lambda: attributions.assign('maria', 'topic_c'),
            lambda: attributions.assign('maria', 'unknown_topic'),
            lambda: attributions.assign('nobody', 'topic_b'),
            lambda: attributions.set_password('nobody', 'other-password'),
            lambda: attributions.set_admin('nobody'),
        ]
        for command in invalid:
            with self.assertRaises(manage_users.ManageUsersError):
                command()
        attributions.save()
        self.assertEqual(self.saved(), before)

    def test_changes_not_saved_are_dropped(self):
        self.add_annotator('maria', ['topic_a'])
        before = self.saved()
        with self.attributions() as attributions:
            attributions.add_user('joao', 'joao-password')
            attributions.assign('maria', 'topic_b')
            # not saved yet: other connections do not see the changes
            self.assertEqual(self.saved(), before)
        self.assertEqual(self.saved(), before)

    def test_checks_see_what_others_saved(self):
        # two processes (the site and the terminal) open the database
        first = self.attributions()
        second = self.attributions()
        second.add_user('maria', 'maria-password')
        second.save()
        with self.assertRaises(manage_users.ManageUsersError):
            first.add_user('maria', 'other-password')
        first.add_user('joao', 'joao-password')
        first.save()
        self.assertEqual(sorted(self.saved()), ['joao', 'maria'])

    def test_database_refuses_inconsistent_rows(self):
        self.add_annotator('maria', ['topic_a'])
        attributions = self.attributions()
        attributions._begin()
        refused = [
            ("INSERT INTO attributions (username, topic, profile, target) "
             "VALUES ('nobody', 'topic_b', 'annotator', 'x.kpc')"),
            ("INSERT INTO attributions (username, topic, profile, target) "
             "VALUES ('maria', 'topic_b', 'reviewer', 'y.kpc')"),
            # two users writing the same annotation file
            ("INSERT INTO attributions (username, topic, profile, target) "
             "VALUES ('maria', 'topic_b', 'annotator', "
             "'annotations/maria/topic_a.kpc')"),
            ("UPDATE attributions SET status = 'done'"),
        ]
        for sql in refused:
            with self.assertRaises(manage_users.ManageUsersError, msg=sql):
                attributions._write((sql, ()))

    def test_adjudicator(self):
        self.add_annotator('maria', ['topic_a'])
        self.add_annotator('joao', ['topic_a'])
        attributions = self.attributions()
        attributions.add_user('ana', 'adjudicator-password')
        with self.assertRaises(manage_users.ManageUsersError):
            # ana does not annotate topic_a
            attributions.assign_adjudicator('ana', 'topic_a', ['maria', 'ana'])
        target = attributions.assign_adjudicator(
            'ana', 'topic_a', ['maria', 'joao'])
        attributions.create_blank_file(target)
        attributions.save()

        model = self.model()
        self.assertEqual(model.get_annotation_profile('ana', 'topic_a'),
                         'adjudicator')
        self.assertEqual(
            model.get_annotation_files('ana', 'topic_a')['sources'],
            ['annotations/maria/topic_a.kpc', 'annotations/joao/topic_a.kpc'])
        self.assertTrue(
            (self.dataset_path / 'annotations/ana/topic_a.json').exists())

    def test_set_password(self):
        self.add_annotator('maria', ['topic_a'])
        self.add_annotator('joao', ['topic_a'], password='joao-password')
        attributions = self.attributions()
        attributions.set_password('maria', 'second-password')
        attributions.save()

        model = self.model()
        self.assertTrue(model.validate_password('maria', 'second-password'))
        self.assertFalse(model.validate_password('maria', 'first-password'))
        self.assertTrue(model.validate_password('joao', 'joao-password'))

    def test_existing_annotation_is_kept(self):
        annotation = self.dataset_path / 'annotations/maria/topic_a.json'
        annotation.parent.mkdir(parents=True)
        annotation.write_text('{"keep": true}')
        self.add_annotator('maria', ['topic_a'])
        self.assertEqual(annotation.read_text(), '{"keep": true}')

    def test_blank_file_matches_existing_annotations(self):
        # same keyphrases as the annotation files of the dataset
        dataset_path = Path(os.getcwd()) / 'dataset'
        existing = dataset_path / 'annotations/akira/death_penalty.json'
        if not existing.exists():
            self.skipTest('dataset not available')
        blank = manage_users.blank_annotation(
            dataset_path / 'keyphrases/collected/death_penalty.tsv',
            CLUSTER_IDS_LENGTH)
        with open(existing) as f:
            data = json.load(f)
        self.assertEqual(blank['keyphrases'], data['keyphrases'])
        self.assertEqual(blank['clusters'].keys(), data['clusters'].keys())

    def test_admin_role(self):
        self.create_database('[admin] # admin profile\npassword = "hash"\n')
        self.add_annotator('maria', ['topic_a'])
        attributions = self.attributions()
        attributions.add_user('chefe', 'chefe-password', admin=True)
        attributions.set_admin('maria')
        attributions.save()

        model = self.model()
        self.assertTrue(model.is_admin('chefe'))
        self.assertTrue(model.is_admin('maria'))
        # the old account named "admin" has no role
        self.assertFalse(model.is_admin('admin'))
        self.assertEqual(model.get_topics('maria'), ['topic_a'])
        self.assertTrue(model.validate_password('maria', 'first-password'))

        attributions = self.attributions()
        attributions.set_admin('maria', False)
        # granting twice keeps the role
        attributions.set_admin('chefe')
        attributions.save()
        model = self.model()
        self.assertFalse(model.is_admin('maria'))
        self.assertTrue(model.is_admin('chefe'))
        with self.assertRaises(manage_users.ManageUsersError):
            self.attributions().set_admin('nobody')

    def test_summary(self):
        self.add_annotator('maria', ['topic_a', 'topic_b'])
        self.add_annotator('joao', ['topic_a'])
        attributions = self.attributions()
        attributions.add_user('ana', 'adjudicator-password', admin=True)
        attributions.assign_adjudicator('ana', 'topic_a', ['joao', 'maria'])
        attributions.save()
        os.remove(self.dataset_path / 'annotations/maria/topic_b.json')

        summary = {user['username']: user
                   for user in self.attributions().summary()}
        self.assertEqual(summary['ana'], {
            'username': 'ana', 'is_admin': True, 'annotator_topics': [],
            'adjudications': [
                {'topic': 'topic_a', 'annotators': ['joao', 'maria']}],
            # the blank file of ana was not created
            'missing_files': ['topic_a']})
        self.assertEqual(summary['maria']['annotator_topics'],
                         ['topic_a', 'topic_b'])
        self.assertEqual(summary['maria']['missing_files'], ['topic_b'])
        self.assertEqual(self.attributions().topics(), [
            {'name': 'topic_a', 'has_embeddings': True},
            {'name': 'topic_b', 'has_embeddings': True},
            {'name': 'topic_c', 'has_embeddings': False}])

    def test_mapping_is_written_without_passwords(self):
        self.create_database('[admin] # admin profile\npassword = "hash"\n')
        self.add_annotator('maria', ['topic_a', 'topic_b'])
        self.add_annotator('joao', ['topic_a'])
        attributions = self.attributions()
        attributions.add_user('ana', 'adjudicator-password', admin=True)
        attributions.assign_adjudicator('ana', 'topic_a', ['maria', 'joao'])
        attributions.save()

        mapping_filepath = self.dataset_path / 'annotations/attributions.json'
        text = mapping_filepath.read_text(encoding='utf-8')
        for secret in ('password', 'role', '$2b$', 'hash'):
            self.assertNotIn(secret, text)
        mapping = json.loads(text)
        # accounts without topics are left out
        self.assertEqual(sorted(mapping), ['ana', 'joao', 'maria'])
        self.assertEqual(mapping['maria']['topic_a'], {
            'profile': 'annotator',
            'annotation_files': {
                'source': 'keyphrases/collected/topic_a.tsv',
                'target': 'annotations/maria/topic_a.kpc'},
            'annotation_status': 'assigned',
            'annotation_task': 'keyphrase_clustering'})
        self.assertEqual(
            mapping['ana']['topic_a']['annotation_files']['sources'],
            ['annotations/maria/topic_a.kpc', 'annotations/joao/topic_a.kpc'])

        # the agreement report pairs the annotators, not the adjudicator
        with mock.patch.dict(config, {'dataset_path': str(self.dataset_path)}):
            files = agreement_report.get_annotation_files(mapping_filepath)
        self.assertEqual(files, {
            'topic_a': {
                'joao': f'{self.dataset_path}/annotations/joao/topic_a.kpc',
                'maria': f'{self.dataset_path}/annotations/maria/topic_a.kpc'},
            'topic_b': {
                'maria': f'{self.dataset_path}/annotations/maria/topic_b.kpc'},
        })

    # import of the old attributions.toml

    def test_import_old_attributions(self):
        self.assertTrue(self.create_database(OLD_ATTRIBUTIONS))
        self.assertEqual(
            self.saved(), toml_as_loaded(tomli.loads(OLD_ATTRIBUTIONS)))
        # the old file is kept as it was, and read only once
        self.assertEqual(self.attributions_filepath.read_text(
            encoding='utf-8'), OLD_ATTRIBUTIONS)
        self.attributions_filepath.write_text('[nobody]\n')
        self.assertFalse(self.create_database())
        self.assertNotIn('nobody', self.saved())

        model = self.model()
        self.assertTrue(model.is_admin('chefe'))
        self.assertFalse(model.is_admin('admin'))
        self.assertEqual(model.get_topics(), ['topic_a'])
        self.assertEqual(model.get_annotation_files('ana', 'topic_a'), {
            'sources': ['annotations/maria/topic_a.kpc',
                        'annotations/joao/topic_a.kpc'],
            'target': 'annotations/ana/topic_a.kpc'})

    def test_import_of_the_dataset_attributions(self):
        # the attributions file of this machine, when there is one
        existing = Path(os.getcwd()) / 'dataset' / 'attributions.toml'
        if not existing.exists():
            self.skipTest('dataset/attributions.toml not available')
        self.create_database(existing.read_text(encoding='utf-8'))
        with open(existing, 'rb') as f:
            self.assertEqual(self.saved(), toml_as_loaded(tomli.load(f)))

    def test_invalid_old_attributions_create_no_database(self):
        adjudicator = OLD_ATTRIBUTIONS.split('[ana]')[1]
        invalid = [
            '[maria\npassword = "x"\n',
            '[maria]\npassword = "x"\nname = "Maria"\n',
            '[maria]\nrole = "admin"\n',
            '[maria]\npassword = "x"\nrole = "owner"\n',
            '[maria]\npassword = "x"\n[maria.attributions.topic_a]\n'
            'profile = "reviewer"\nannotation_files.target = "a.kpc"\n',
            '[maria]\npassword = "x"\n[maria.attributions.topic_a]\n'
            'profile = "annotator"\nannotation_files.target = "a.kpc"\n'
            'annotation_status = "done"\n',
            '[maria]\npassword = "x"\n[maria.attributions.topic_a]\n'
            'profile = "annotator"\n',
            '[maria]\npassword = "x"\n[maria.attributions.topic_a]\n'
            'profile = "annotator"\nannotation_files.sources = ["a.kpc"]\n'
            'annotation_files.target = "b.kpc"\n',
            # the adjudicator without the users it refers to is fine, but
            # not three sources
            '[ana]' + adjudicator.replace(
                '"annotations/joao/topic_a.kpc"',
                '"annotations/joao/topic_a.kpc", "annotations/x/topic_a.kpc"'),
        ]
        for old_attributions in invalid:
            with self.assertRaises(database.DatabaseError,
                                   msg=old_attributions):
                self.create_database(old_attributions)
            self.assertEqual(sorted(os.listdir(self.dataset_path)),
                             ['attributions.toml', 'keyphrases'])

    def test_missing_database(self):
        with self.assertRaises(manage_users.ManageUsersError):
            manage_users.Attributions(
                self.dataset_path, self.database_filepath, CLUSTER_IDS_LENGTH)
        with self.assertRaises(database.DatabaseError):
            self.model()
        # opening it does not create an empty one
        self.assertFalse(self.database_filepath.exists())

    def run_cli(self, *argv):
        output = io.StringIO()
        paths = {'dataset_path': str(self.dataset_path),
                 'database_filepath': str(self.database_filepath),
                 'attributions_filepath': str(self.attributions_filepath),
                 'cluster_ids_length': CLUSTER_IDS_LENGTH}
        with mock.patch.dict(config, paths), \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output):
            status = manage_users_cli.main(list(argv))
        return status, output.getvalue()

    def test_cli(self):
        status, output = self.run_cli(
            'add', 'maria', '--generate', '--admin', '--topics', 'topic_a')
        self.assertEqual(status, 0)
        self.assertIn('Senha gerada para maria', output)
        self.assertEqual(self.run_cli('admin', 'maria', '--revoke')[0], 0)
        status, output = self.run_cli('list')
        self.assertEqual(status, 0)
        self.assertIn('topic_a', output)
        self.assertNotIn('(admin)', output)
        self.assertEqual(self.run_cli('admin', 'maria')[0], 0)
        self.assertIn('maria (admin)', self.run_cli('list')[1])
        status, output = self.run_cli('assign', 'maria', 'topic_c')
        self.assertEqual(status, 1)
        self.assertIn('não tem embeddings', output)

        mapping_filepath = self.dataset_path / 'annotations/attributions.json'
        os.remove(mapping_filepath)
        status, output = self.run_cli('export')
        self.assertEqual(status, 0)
        with open(mapping_filepath, encoding='utf-8') as f:
            self.assertEqual(list(json.load(f)['maria']), ['topic_a'])

    def test_cli_imports_old_attributions(self):
        self.attributions_filepath.write_text(
            OLD_ATTRIBUTIONS, encoding='utf-8')
        status, output = self.run_cli('list')
        self.assertEqual(status, 0)
        self.assertIn('chefe (admin)', output)
        self.assertIn('anotadores: maria, joao', output)

        self.database_filepath.unlink()
        self.attributions_filepath.write_text('[maria\n', encoding='utf-8')
        status, output = self.run_cli('list')
        self.assertEqual(status, 1)
        self.assertIn('inválido', output)


if __name__ == '__main__':
    unittest.main()
