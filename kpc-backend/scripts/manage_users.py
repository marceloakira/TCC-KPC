'''
Cadastro de usuários e atribuições (dataset/kpc.db), pelo terminal

Faz o mesmo que a tela de administração do site (keyphrase_curation/model/
user_admin.py tem as regras). É o caminho para criar o primeiro
administrador, que depois cadastra os demais pela tela. As senhas são
gravadas como hash bcrypt e nunca são exibidas; a exceção é a senha gerada
com --generate, mostrada uma única vez.

Se o banco ainda não existe, ele é criado; havendo um dataset/
attributions.toml (o formato antigo do cadastro), o conteúdo é importado.

Uso (de kpc-backend, com src no PYTHONPATH):
    python scripts/manage_users.py add maria --topics death_penalty gun_control
    python scripts/manage_users.py add joao --generate --topics death_penalty
    python scripts/manage_users.py add chefe --generate --admin
    python scripts/manage_users.py admin bruno             # dá o papel
    python scripts/manage_users.py admin bruno --revoke    # tira o papel
    python scripts/manage_users.py assign maria marijuana_legalization
    python scripts/manage_users.py adjudicator ana death_penalty \
        --annotators maria joao
    python scripts/manage_users.py password maria
    python scripts/manage_users.py list
    python scripts/manage_users.py export   # regrava o mapeamento

Toda mudança regrava dataset/annotations/attributions.json: quem anota ou
adjudica cada tópico, sem senhas, para versionar junto com as anotações.

No servidor (deploy/README.md):
    docker compose exec backend python scripts/manage_users.py list
'''
import argparse
import getpass
import sys

from keyphrase_curation import config
from keyphrase_curation.model.database import DatabaseError, ensure_database
from keyphrase_curation.model.user_admin import (  # noqa: F401
    Attributions, ManageUsersError, MIN_PASSWORD_LENGTH, blank_annotation,
    check_password, generate_password)


def read_password(generate):
    '''(password, generated)'''
    if generate:
        return generate_password(), True
    password = getpass.getpass('Senha: ')
    check_password(password)
    if getpass.getpass('Repita a senha: ') != password:
        raise ManageUsersError('as senhas não conferem')
    return password, False


def assign_topics(attributions, user, topics):
    targets = []
    for topic in topics:
        targets.append(attributions.assign(user, topic))
    return targets


def report_files(attributions, targets):
    for target in targets:
        created = attributions.create_blank_file(target)
        status = 'criado' if created else 'já existia, mantido'
        print(f'  {attributions.json_filepath(target)}: {status}')


def list_attributions(attributions):
    for user in attributions.summary():
        name = user['username'] + (' (admin)' if user['is_admin'] else '')
        lines = []
        for topic in user['annotator_topics']:
            lines.append((topic, 'annotator', ''))
        for adjudication in user['adjudications']:
            annotators = ', '.join(adjudication['annotators'])
            lines.append((adjudication['topic'], 'adjudicator',
                          f'  (anotadores: {annotators})'))
        if not lines:
            print(f'{name:<16} (sem tópicos)')
        for topic, profile, extra in sorted(lines):
            file_status = 'ARQUIVO FALTANDO' \
                if topic in user['missing_files'] else 'arquivo ok'
            print(f'{name:<16} {topic:<24} {profile:<12} {file_status}{extra}')


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Cadastro de usuários e atribuições do KPC')
    commands = parser.add_subparsers(dest='command', required=True)

    add = commands.add_parser(
        'add', help='cria um usuário (e atribui tópicos como anotador)')
    add.add_argument('user')
    add.add_argument('--topics', nargs='*', default=[],
                     help='tópicos atribuídos como anotador')
    add.add_argument('--generate', action='store_true',
                     help='gera uma senha aleatória e mostra uma vez')
    add.add_argument('--admin', action='store_true',
                     help='o usuário administra o cadastro pelo site')

    admin = commands.add_parser(
        'admin', help='dá (ou tira) o papel de administrador')
    admin.add_argument('user')
    admin.add_argument('--revoke', action='store_true',
                       help='tira o papel de administrador')

    assign = commands.add_parser(
        'assign', help='atribui tópicos a um usuário como anotador')
    assign.add_argument('user')
    assign.add_argument('topics', nargs='+')

    adjudicator = commands.add_parser(
        'adjudicator', help='atribui um tópico a um usuário como adjudicador')
    adjudicator.add_argument('user')
    adjudicator.add_argument('topic')
    adjudicator.add_argument('--annotators', nargs=2, required=True,
                             metavar=('ANOTADOR1', 'ANOTADOR2'))

    password = commands.add_parser('password', help='troca a senha')
    password.add_argument('user')
    password.add_argument('--generate', action='store_true',
                          help='gera uma senha aleatória e mostra uma vez')

    commands.add_parser('list', help='lista usuários e atribuições')

    commands.add_parser(
        'export', help='regrava o mapeamento de quem anota cada tópico '
                       '(annotations/attributions.json, sem senhas)')

    args = parser.parse_args(argv)

    try:
        ensure_database(
            config['database_filepath'], config['attributions_filepath'])
        with Attributions(
                config['dataset_path'], config['database_filepath'],
                config['cluster_ids_length']) as attributions:
            return run(attributions, args)
    except (ManageUsersError, DatabaseError) as e:
        print(f'Erro: {e}. Nada foi alterado.', file=sys.stderr)
        return 1


def run(attributions, args):
    if args.command == 'list':
        list_attributions(attributions)
        return 0
    if args.command == 'export':
        print(f'{attributions.export_mapping()} atualizado.')
        return 0

    generated_password = None
    targets = []
    if args.command == 'add':
        attributions.check_new_user(args.user)
        password_value, generated = read_password(args.generate)
        attributions.add_user(args.user, password_value, args.admin)
        targets = assign_topics(attributions, args.user, args.topics)
        generated_password = password_value if generated else None
    elif args.command == 'admin':
        attributions.set_admin(args.user, not args.revoke)
    elif args.command == 'assign':
        targets = assign_topics(attributions, args.user, args.topics)
    elif args.command == 'adjudicator':
        targets = [attributions.assign_adjudicator(
            args.user, args.topic, args.annotators)]
    elif args.command == 'password':
        attributions.check_user(args.user)
        password_value, generated = read_password(args.generate)
        attributions.set_password(args.user, password_value)
        generated_password = password_value if generated else None

    # blank files first: a failure here leaves the attributions untouched
    report_files(attributions, targets)
    attributions.save()
    print(f'{attributions.filepath} atualizado ({args.command} {args.user}).')
    if generated_password:
        print(f'Senha gerada para {args.user} (anote; ela não será '
              f'mostrada de novo): {generated_password}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
