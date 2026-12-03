'''
Banco SQLite do cadastro (dataset/kpc.db): usuários, senhas, papéis e
atribuições de tópicos.

Substitui o dataset/attributions.toml. Na primeira vez (ensure_database), se
o banco ainda não existe e há um attributions.toml, o cadastro é importado
dele; o arquivo TOML fica como está e deixa de ser lido. Anotações,
keyphrases e embeddings continuam em arquivos, versionados no git.

O restante do backend recebe o cadastro no mesmo formato do antigo
attributions.toml (load_attributions), então quem só lê não mudou.
'''
import logging
import os
import sqlite3
from pathlib import Path

import tomli

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
ADMIN_ROLE = 'admin'
PROFILES = ('annotator', 'adjudicator')
STATUSES = ('assigned', 'started', 'finished', 'adjudicated')
DEFAULT_STATUS = 'assigned'
DEFAULT_TASK = 'keyphrase_clustering'

SCHEMA = f'''
CREATE TABLE users (
    username TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1))
);

-- the user annotates or adjudicates the topic
CREATE TABLE attributions (
    username TEXT NOT NULL REFERENCES users (username),
    topic TEXT NOT NULL,
    profile TEXT NOT NULL CHECK (profile IN {PROFILES}),
    -- annotation file of the user, relative to the dataset
    target TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT '{DEFAULT_STATUS}'
        CHECK (status IN {STATUSES}),
    task TEXT NOT NULL DEFAULT '{DEFAULT_TASK}',
    PRIMARY KEY (username, topic)
);

-- files the attribution starts from: the keyphrases of the topic
-- (annotator) or the files of the two annotators (adjudicator, position 1
-- is the reference for the cluster numbering)
CREATE TABLE attribution_sources (
    username TEXT NOT NULL,
    topic TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position IN (1, 2)),
    source TEXT NOT NULL,
    PRIMARY KEY (username, topic, position),
    UNIQUE (username, topic, source),
    FOREIGN KEY (username, topic) REFERENCES attributions (username, topic)
);
'''

USER_KEYS = {'password', 'role', 'attributions'}
ATTRIBUTION_KEYS = {
    'profile', 'annotation_files', 'annotation_status', 'annotation_task'}
FILE_KEYS = {'source', 'sources', 'target'}


class DatabaseError(Exception):
    '''The database is missing or attributions.toml cannot be imported'''


def _open(filepath, mode):
    uri = f'{Path(filepath).resolve().as_uri()}?mode={mode}'
    connection = sqlite3.connect(
        uri, uri=True, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    return connection


def connect(database_filepath):
    '''Connection in autocommit mode: transactions are explicit
    (BEGIN ... COMMIT)'''
    if not Path(database_filepath).exists():
        raise DatabaseError(
            f'cadastro não encontrado: {database_filepath} (ele é criado '
            'quando o backend ou o scripts/manage_users.py roda)')
    connection = _open(database_filepath, 'rw')
    version = connection.execute('PRAGMA user_version').fetchone()[0]
    if version != SCHEMA_VERSION:
        connection.close()
        raise DatabaseError(
            f'{database_filepath} não é um cadastro do KPC na versão '
            f'{SCHEMA_VERSION} (versão {version})')
    return connection


def load_attributions(connection):
    '''{user: {"password", "role" (admins only), "attributions": {topic:
    {"profile", "annotation_files", "annotation_status",
    "annotation_task"}}}}, the format of the old attributions.toml'''
    data = {}
    for row in connection.execute(
            'SELECT username, password_hash, is_admin FROM users'):
        user = {'password': row['password_hash'], 'attributions': {}}
        if row['is_admin']:
            user['role'] = ADMIN_ROLE
        data[row['username']] = user
    sources = {}
    for row in connection.execute(
            'SELECT username, topic, source FROM attribution_sources '
            'ORDER BY username, topic, position'):
        sources.setdefault(
            (row['username'], row['topic']), []).append(row['source'])
    for row in connection.execute('SELECT * FROM attributions'):
        topic_sources = sources.get((row['username'], row['topic']), [])
        files = {}
        if row['profile'] == 'adjudicator':
            files['sources'] = topic_sources
        elif topic_sources:
            files['source'] = topic_sources[0]
        files['target'] = row['target']
        data[row['username']]['attributions'][row['topic']] = {
            'profile': row['profile'],
            'annotation_files': files,
            'annotation_status': row['status'],
            'annotation_task': row['task'],
        }
    return data


def read_attributions(database_filepath):
    '''load_attributions from a consistent snapshot of the database'''
    connection = connect(database_filepath)
    try:
        connection.execute('BEGIN')
        data = load_attributions(connection)
        connection.execute('COMMIT')
        return data
    finally:
        connection.close()


def _check_keys(where, table, allowed):
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise DatabaseError(
            f'{where}: chave desconhecida {", ".join(unknown)} (o cadastro '
            'não teria onde guardá-la; remova-a do arquivo para importar)')


def import_toml(connection, toml_filepath):
    '''Inserts the users and attributions of attributions.toml; unknown
    keys stop the import, so nothing is left behind'''
    try:
        with open(toml_filepath, 'rb') as f:
            data = tomli.load(f)
    except tomli.TOMLDecodeError as e:
        raise DatabaseError(f'{toml_filepath} inválido: {e}')
    for user, table in data.items():
        where = f'{toml_filepath} [{user}]'
        _check_keys(where, table, USER_KEYS)
        if not isinstance(table.get('password'), str):
            raise DatabaseError(f'{where}: sem password')
        if table.get('role') not in (None, ADMIN_ROLE):
            raise DatabaseError(f'{where}: role desconhecido {table["role"]}')
        connection.execute(
            'INSERT INTO users (username, password_hash, is_admin) '
            'VALUES (?, ?, ?)',
            (user, table['password'], int(table.get('role') == ADMIN_ROLE)))
        for topic, attribution in table.get('attributions', {}).items():
            where = f'{toml_filepath} [{user}.attributions.{topic}]'
            _check_keys(where, attribution, ATTRIBUTION_KEYS)
            files = attribution.get('annotation_files', {})
            _check_keys(where, files, FILE_KEYS)
            profile = attribution.get('profile')
            if profile == 'adjudicator':
                sources = files.get('sources')
                valid = 'source' not in files and isinstance(sources, list)
            else:
                sources = [files['source']] if 'source' in files else []
                valid = 'sources' not in files
            if not valid or not all(isinstance(s, str) for s in sources):
                raise DatabaseError(
                    f'{where}: o anotador tem um source e o adjudicador, '
                    'uma lista sources')
            try:
                connection.execute(
                    'INSERT INTO attributions '
                    '(username, topic, profile, target, status, task) '
                    'VALUES (?, ?, ?, ?, ?, ?)',
                    (user, topic, profile, files.get('target'),
                     attribution.get('annotation_status', DEFAULT_STATUS),
                     attribution.get('annotation_task', DEFAULT_TASK)))
                connection.executemany(
                    'INSERT INTO attribution_sources '
                    '(username, topic, position, source) VALUES (?, ?, ?, ?)',
                    [(user, topic, position, source)
                     for position, source in enumerate(sources, 1)])
            except sqlite3.IntegrityError as e:
                raise DatabaseError(
                    f'{where}: recusado pelo banco ({e}); profile é '
                    f'{" ou ".join(PROFILES)}, target é obrigatório e '
                    f'único, annotation_status é {", ".join(STATUSES)} e um '
                    'adjudicador compara até dois arquivos diferentes')


def ensure_database(database_filepath, attributions_filepath=None):
    '''Creates the database if it does not exist, importing
    attributions_filepath when it exists; True if it was created'''
    database_filepath = Path(database_filepath)
    if database_filepath.exists():
        return False
    database_filepath.parent.mkdir(parents=True, exist_ok=True)
    tmp_filepath = database_filepath.with_name(
        f'{database_filepath.name}.{os.getpid()}.tmp')
    tmp_filepath.unlink(missing_ok=True)
    toml_filepath = Path(attributions_filepath) \
        if attributions_filepath else None
    imported = toml_filepath is not None and toml_filepath.exists()
    # built aside and moved in place at the end: an import that fails
    # leaves no half-filled database behind
    connection = _open(tmp_filepath, 'rwc')
    try:
        connection.executescript(SCHEMA)
        connection.execute('BEGIN')
        if imported:
            import_toml(connection, toml_filepath)
        connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
        connection.execute('COMMIT')
    except BaseException:
        connection.close()
        tmp_filepath.unlink(missing_ok=True)
        raise
    connection.close()
    try:
        # a link never replaces a database another process created meanwhile
        os.link(tmp_filepath, database_filepath)
    except FileExistsError:
        return False
    except OSError:
        # file systems without hard links
        os.replace(tmp_filepath, database_filepath)
    finally:
        tmp_filepath.unlink(missing_ok=True)
    if imported:
        logger.warning(
            'cadastro importado de %s para %s; o arquivo TOML não é mais '
            'lido', toml_filepath, database_filepath)
    return True
