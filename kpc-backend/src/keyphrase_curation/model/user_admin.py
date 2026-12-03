'''
Mudanças no cadastro de usuários e atribuições (dataset/kpc.db,
model/database.py)

Usado pela tela de administração (api/admin.py) e pelo terminal
(scripts/manage_users.py). Cria usuários, atribui tópicos e cria os arquivos
de anotação em branco (dataset/annotations/<usuário>/<tópico>.json) a partir
das keyphrases coletadas (dataset/keyphrases/collected/<tópico>.tsv). As
senhas são gravadas como hash bcrypt.

As mudanças de um Attributions ficam numa transação, gravada só por save():
ou tudo entra no banco, ou nada. Arquivos de anotação que já existem nunca
são sobrescritos.

A cada mudança, o mapeamento de quem anota ou adjudica cada tópico, sem
senhas nem papéis, é regravado em dataset/annotations/attributions.json. Ele
fica junto das anotações e é versionado com elas, para que as métricas de
concordância (scripts/agreement_report.py) possam ser refeitas sem o
cadastro.
'''
import csv
import json
import logging
import os
import re
import secrets
import sqlite3
from pathlib import Path

from keyphrase_curation.model import database
from keyphrase_curation.model.database import ADMIN_ROLE, DatabaseError
from keyphrase_curation.util.security import get_password_hash

# passlib 1.7.4 warns (with a traceback) that it cannot read the version
# of bcrypt 4; hashing works
logging.getLogger('passlib').setLevel(logging.ERROR)

USERNAME_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]{2,31}$')
TOPIC_PATTERN = re.compile(r'^[a-z0-9_]+$')
MIN_PASSWORD_LENGTH = 8
# relative to the dataset, next to the annotation files it describes
MAPPING_RELATIVE_PATH = Path('annotations') / 'attributions.json'


class ManageUsersError(Exception):
    '''Invalid change: nothing is changed'''


def generate_password():
    return secrets.token_urlsafe(12)


def check_password(password):
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ManageUsersError(
            f'a senha deve ter pelo menos {MIN_PASSWORD_LENGTH} caracteres')


def blank_annotation(collected_filepath, cluster_ids_length):
    '''Annotation data with every keyphrase of the topic and empty clusters,
    in the format of dataset/annotations/<user>/<topic>.json'''
    with open(collected_filepath, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f, delimiter='\t'))
    # keyphrase ids follow the order of the rows, as in the existing files
    keyphrases = {
        str(keyphrase_id): {
            'keyphrase': row['keyphrase'],
            # some files spell the column "colected_from"
            'collected_from':
                row.get('collected_from', row.get('colected_from', '')),
        }
        for keyphrase_id, row in enumerate(rows, 1)
    }
    clusters = {
        str(cluster_id): {
            'keyphrases': [],
            'selected': 0,
            'keyphrase1_selected': 0,
            'keyphrase2_selected': 0,
            'alias': '',
        }
        for cluster_id in range(1, cluster_ids_length + 1)
    }
    return {'keyphrases': keyphrases, 'clusters': clusters}


class Attributions:
    '''The user database and the annotation files of the dataset; use it in
    a with block, which closes it and drops the changes not saved'''

    def __init__(self, dataset_path, database_filepath,
                 cluster_ids_length):
        self.dataset_path = Path(dataset_path)
        self.filepath = Path(database_filepath)
        self.cluster_ids_length = cluster_ids_length
        try:
            self.connection = database.connect(self.filepath)
        except DatabaseError as e:
            raise ManageUsersError(str(e))
        try:
            self.connection.execute('BEGIN')
            self.data = database.load_attributions(self.connection)
            self.connection.execute('COMMIT')
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def close(self):
        if self.connection is None:
            return
        if self.connection.in_transaction:
            self.connection.execute('ROLLBACK')
        self.connection.close()
        self.connection = None

    # queries

    def users(self):
        return sorted(self.data)

    def attributions(self, user):
        return self.data.get(user, {}).get('attributions', {})

    def is_admin(self, user):
        return self.data.get(user, {}).get('role') == ADMIN_ROLE

    def collected_filepath(self, topic):
        return self.dataset_path / 'keyphrases' / 'collected' / f'{topic}.tsv'

    def embeddings_filepath(self, topic):
        return self.dataset_path / 'keyphrases' / 'embeddings' / f'{topic}.pkl'

    def json_filepath(self, target):
        return (self.dataset_path / target).with_suffix('.json')

    def available_topics(self):
        collected_path = self.dataset_path / 'keyphrases' / 'collected'
        return sorted(path.stem for path in collected_path.glob('*.tsv'))

    def topics(self):
        '''Topics with collected keyphrases; only the ones with embeddings
        can be attributed'''
        return [
            {'name': topic,
             'has_embeddings': self.embeddings_filepath(topic).exists()}
            for topic in self.available_topics()
        ]

    def summary(self):
        '''Users with their role and attributions'''
        users = []
        for user in self.users():
            annotator_topics = []
            adjudications = []
            missing_files = []
            for topic, attribution in sorted(self.attributions(user).items()):
                files = attribution.get('annotation_files', {})
                target = files.get('target')
                if not target or not self.json_filepath(target).exists():
                    missing_files.append(topic)
                if attribution.get('profile') == 'adjudicator':
                    adjudications.append({
                        'topic': topic,
                        'annotators': [Path(source).parent.name
                                       for source in files.get('sources', [])],
                    })
                else:
                    annotator_topics.append(topic)
            users.append({
                'username': user,
                'is_admin': self.is_admin(user),
                'annotator_topics': annotator_topics,
                'adjudications': adjudications,
                'missing_files': missing_files,
            })
        return users

    def mapping(self):
        '''{user: {topic: attribution}} of the users with topics, without
        passwords and roles: who annotates or adjudicates each topic, and in
        which files'''
        return {user: self.attributions(user) for user in self.users()
                if self.attributions(user)}

    def mapping_filepath(self):
        return self.dataset_path / MAPPING_RELATIVE_PATH

    # checks

    def check_new_user(self, user):
        if not USERNAME_PATTERN.match(user):
            raise ManageUsersError(
                f'nome de usuário inválido: {user} (use de 3 a 32 letras '
                'minúsculas, números, "_" ou "-")')
        if user in self.data:
            raise ManageUsersError(f'o usuário {user} já existe')

    def check_user(self, user):
        if user not in self.data:
            raise ManageUsersError(f'o usuário {user} não existe')

    def check_topic(self, user, topic):
        if not TOPIC_PATTERN.match(topic) \
                or not self.collected_filepath(topic).exists():
            raise ManageUsersError(
                f'tópico desconhecido: {topic} (tópicos com keyphrases '
                f'coletadas: {", ".join(self.available_topics())})')
        if not self.embeddings_filepath(topic).exists():
            raise ManageUsersError(
                f'o tópico {topic} não tem embeddings '
                f'({self.embeddings_filepath(topic)}); sem eles a tela de '
                'agrupamento não abre')
        if topic in self.attributions(user):
            raise ManageUsersError(
                f'o tópico {topic} já está atribuído a {user}')

    # changes

    def _begin(self):
        '''Starts the transaction of the changes, taking the write lock of
        the database, and reloads the data: the checks see what other
        processes saved'''
        if not self.connection.in_transaction:
            self.connection.execute('BEGIN IMMEDIATE')
            self.data = database.load_attributions(self.connection)

    def _write(self, *statements):
        '''Runs the (sql, parameters) statements of one change: all of them
        or, if the database refuses one, none'''
        self.connection.execute('SAVEPOINT change')
        try:
            for sql, parameters in statements:
                self.connection.execute(sql, parameters)
        except BaseException as e:
            self.connection.execute('ROLLBACK TO change')
            self.connection.execute('RELEASE change')
            if isinstance(e, sqlite3.IntegrityError):
                raise ManageUsersError(
                    f'mudança recusada pelo banco: {e}') from e
            raise
        self.connection.execute('RELEASE change')
        self.data = database.load_attributions(self.connection)

    def _insert_attribution(self, user, topic, profile, target, sources):
        self._write(
            ('INSERT INTO attributions (username, topic, profile, target) '
             'VALUES (?, ?, ?, ?)', (user, topic, profile, target)),
            *[('INSERT INTO attribution_sources '
               '(username, topic, position, source) VALUES (?, ?, ?, ?)',
               (user, topic, position, source))
              for position, source in enumerate(sources, 1)])

    def add_user(self, user, password, admin=False):
        self._begin()
        self.check_new_user(user)
        self._write(
            ('INSERT INTO users (username, password_hash, is_admin) '
             'VALUES (?, ?, ?)',
             (user, get_password_hash(password), int(admin))))

    def assign(self, user, topic):
        '''Attributes the topic to the user, as annotator'''
        self._begin()
        self.check_user(user)
        self.check_topic(user, topic)
        target = f'annotations/{user}/{topic}.kpc'
        source = f'keyphrases/collected/{topic}.tsv'
        self._insert_attribution(user, topic, 'annotator', target, [source])
        return target

    def assign_adjudicator(self, user, topic, annotators):
        '''Attributes the topic to the user, as adjudicator of the two
        annotators'''
        self._begin()
        self.check_user(user)
        self.check_topic(user, topic)
        if len(annotators) != 2 or len(set(annotators)) != 2 \
                or user in annotators:
            raise ManageUsersError(
                'informe dois anotadores diferentes do adjudicador')
        sources = []
        for annotator in annotators:
            attribution = self.attributions(annotator).get(topic, {})
            if attribution.get('profile') != 'annotator':
                raise ManageUsersError(
                    f'{annotator} não é anotador do tópico {topic}')
            sources.append(attribution['annotation_files']['target'])
        target = f'annotations/{user}/{topic}.kpc'
        self._insert_attribution(user, topic, 'adjudicator', target, sources)
        return target

    def set_password(self, user, password):
        self._begin()
        self.check_user(user)
        self._write(
            ('UPDATE users SET password_hash = ? WHERE username = ?',
             (get_password_hash(password), user)))

    def set_admin(self, user, admin=True):
        '''Gives (or takes away) the admin role of the user'''
        self._begin()
        self.check_user(user)
        self._write(
            ('UPDATE users SET is_admin = ? WHERE username = ?',
             (int(admin), user)))

    def create_blank_file(self, target):
        '''Creates the blank annotation file of the target, if it does not
        exist; returns True if it was created'''
        json_filepath = self.json_filepath(target)
        if json_filepath.exists():
            return False
        topic = json_filepath.stem
        data = blank_annotation(
            self.collected_filepath(topic), self.cluster_ids_length)
        json_filepath.parent.mkdir(parents=True, exist_ok=True)
        with open(json_filepath, 'w') as f:
            json.dump(data, f, indent=4)
        return True

    def export_mapping(self):
        '''Writes the mapping to annotations/attributions.json; keys are
        sorted, so a change shows up as a small diff'''
        filepath = self.mapping_filepath()
        filepath.parent.mkdir(parents=True, exist_ok=True)
        tmp_filepath = filepath.with_name(filepath.name + '.tmp')
        with open(tmp_filepath, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(self.mapping(), f, indent=4, sort_keys=True,
                      ensure_ascii=False)
            f.write('\n')
        os.replace(tmp_filepath, filepath)
        return filepath

    def save(self):
        '''Saves the changes; the mapping is written first, so a failure
        there keeps the database as it was'''
        self.export_mapping()
        if self.connection.in_transaction:
            self.connection.execute('COMMIT')
