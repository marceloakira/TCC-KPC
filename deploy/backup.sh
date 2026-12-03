#!/bin/sh
# Backup periódico dos dados do KPC: anotações e cadastro de usuários.
# Roda no serviço "backup" do docker-compose; /data é a pasta de dados
# (somente leitura) e /backups, onde os arquivos .tar.gz ficam.
#   sh /backup.sh        a cada BACKUP_INTERVAL_HOURS horas, para sempre
#   sh /backup.sh once   um backup só (ex.: antes de uma atualização)
set -u

interval_hours="${BACKUP_INTERVAL_HOURS:-6}"
retention_days="${BACKUP_RETENTION_DAYS:-30}"
database="${DATABASE_FILENAME:-kpc.db}"

# cópia consistente do banco do cadastro, mesmo se o backend estiver
# gravando nele (API de backup do SQLite; copiar o arquivo direto, no meio
# de uma gravação, pode dar uma cópia corrompida)
copy_database() {
    python3 - "$1" "$2" <<'EOF'
import sqlite3
import sys

source = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()
EOF
}

backup() {
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    staging="/backups/.kpc-$stamp"
    paths=""
    for path in annotations attributions.toml; do
        [ -e "/data/$path" ] && paths="$paths $path"
    done
    staged=""
    mkdir -p "$staging"
    if [ -e "/data/$database" ]; then
        if ! copy_database "/data/$database" "$staging/$database"; then
            rm -rf "$staging"
            echo "falha ao copiar o cadastro ($database) em $stamp"
            return 1
        fi
        staged="$database"
    fi
    # o que entra no arquivo: de /data e a cópia do banco (o tar recusa um
    # -C sem arquivos depois)
    set --
    # shellcheck disable=SC2086
    [ -n "$paths" ] && set -- -C /data $paths
    [ -n "$staged" ] && set -- "$@" -C "$staging" "$staged"
    if [ $# -eq 0 ]; then
        rm -rf "$staging"
        echo "nada para copiar em /data"
        return 1
    fi
    # escreve num arquivo temporário: um backup interrompido não fica com
    # cara de backup completo
    tmp="/backups/.kpc-$stamp.tar.gz.tmp"
    if tar -czf "$tmp" "$@"; then
        mv "$tmp" "/backups/kpc-$stamp.tar.gz"
        echo "backup criado: kpc-$stamp.tar.gz"
    else
        rm -f "$tmp"
        rm -rf "$staging"
        echo "falha no backup $stamp"
        return 1
    fi
    rm -rf "$staging"
    find /backups -name 'kpc-*.tar.gz' -mtime +"$retention_days" -delete
}

if [ "${1:-}" = "once" ]; then
    backup
    exit $?
fi

while true; do
    backup
    sleep $((interval_hours * 3600))
done
