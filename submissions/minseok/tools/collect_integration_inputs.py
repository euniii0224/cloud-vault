#!/usr/bin/env python3
"""Collect selected lab sources/evidence without changing the guests.

Run as msk on the OpenNebula frontend after ``sudo -v``. Only the resulting
ZIP is written locally. SSH may record a previously unseen host key. No
credentials, database rows/dumps, data volumes, or complete image configuration
are collected. DB configuration and schema/privilege metadata are read through
the local MariaDB socket. Known C scripts are checked for existence and SHA-256
only. Collection success is not a deployment/security test result.
"""

import base64
import hashlib
import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


REMOTE = r'''
import base64, hashlib, json, subprocess, sys
from pathlib import Path

REPO = Path('/opt/cloud-vault')
SOURCE_PATHS = (
    'app/.dockerignore', 'app/Dockerfile', 'app/main.py', 'app/requirements.txt',
    'web/.dockerignore', 'web/Dockerfile', 'web/app.js',
    'web/default.conf.template', 'web/index.html', 'web/nginx.conf', 'web/style.css',
    'tests/test_app.py', 'tests/test_security_gate.py',
    'security/security_gate.py', 'security/exceptions.json',
    'compose.yaml', 'deploy/deploy.sh',
)
RUNTIME_PATHS = {
    'app': ('/srv/main.py', '/srv/requirements.txt'),
    'web': ('/usr/share/nginx/html/index.html',
            '/usr/share/nginx/html/style.css', '/usr/share/nginx/html/app.js',
            '/etc/nginx/nginx.conf', '/etc/nginx/templates/default.conf.template',
            '/tmp/nginx-conf/default.conf'),
}
C_SCRIPT_PATHS = {
    'app': ('/opt/cloudvault/backup_files.sh', '/opt/cloudvault/watch_login_fail.sh'),
    'db': ('/opt/cloudvault/backup_db.sh', '/opt/cloudvault/watch_db_denied.sh'),
}
INSPECT_FORMAT = (
    '{"image_id":{{json .Image}},"name":{{json .Name}},'
    '"running":{{json .State.Running}},"user":{{json .Config.User}},'
    '"working_dir":{{json .Config.WorkingDir}},'
    '"readonly_rootfs":{{json .HostConfig.ReadonlyRootfs}},'
    '"cap_drop":{{json .HostConfig.CapDrop}},'
    '"security_opt":{{json .HostConfig.SecurityOpt}},'
    '"memory":{{json .HostConfig.Memory}},"nano_cpus":{{json .HostConfig.NanoCpus}},'
    '"pids_limit":{{json .HostConfig.PidsLimit}},'
    '"port_bindings":{{json .HostConfig.PortBindings}},'
    '"mounts":[{{range $i,$m := .Mounts}}{{if $i}},{{end}}'
    '{"name":{{json $m.Name}},"type":{{json $m.Type}},'
    '"destination":{{json $m.Destination}},"rw":{{json $m.RW}}}{{end}}]}'
)

def project_scan(document):
    projected = {k: document[k] for k in
                 ('SchemaVersion', 'ArtifactName', 'ArtifactType') if k in document}
    metadata = document.get('Metadata') or {}
    projected['Metadata'] = {k: metadata[k] for k in
                            ('ImageID', 'OS', 'RepoTags', 'RepoDigests') if k in metadata}
    projected['Results'] = [
        {k: result[k] for k in ('Target', 'Class', 'Type', 'Packages', 'Vulnerabilities')
         if k in result}
        for result in (document.get('Results') or [])
    ]
    return projected

def main():
    role = sys.argv[1]
    if role not in ('app', 'web', 'db'):
        raise ValueError('unsupported role')
    result = {'files': [], 'missing_optional': [], 'errors': []}
    stage = 'initialization'

    def add(name, data, source, **extra):
        result['files'].append(dict(
            name=name, content_base64=base64.b64encode(data).decode('ascii'),
            source=source, **extra
        ))

    def command(args, cwd=None):
        run = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40)
        if run.returncode:
            raise RuntimeError('remote read command failed')
        return run.stdout

    try:
        if role in C_SCRIPT_PATHS:
            stage = 'runtime/' + role + '/c-script-metadata'
            scripts = []
            for filename in C_SCRIPT_PATHS[role]:
                path = Path(filename)
                sha256 = None
                if path.is_file() and not path.is_symlink():
                    with path.open('rb') as stream:
                        sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
                scripts.append({'path': filename, 'exists': path.exists(), 'sha256': sha256})
            add('runtime/' + role + '/c-script-metadata.json',
                json.dumps(scripts, indent=2).encode('utf-8') + b'\n',
                {'paths': list(C_SCRIPT_PATHS[role]), 'operation': 'existence and SHA-256 only'})

        if role == 'db':
            def metadata_rows(query, columns):
                output = command(['mariadb', '--protocol=socket', '--user=root',
                                  '--batch', '--skip-column-names', '-e', query]).decode('utf-8')
                rows = [line.split('\t') for line in output.splitlines() if line]
                if any(len(row) != len(columns) for row in rows):
                    raise ValueError('unexpected metadata columns')
                return [dict(zip(columns, row)) for row in rows]

            stage = 'runtime/db/server-metadata'
            server = metadata_rows(
                'SELECT VERSION(),@@bind_address,@@character_set_server,'
                '@@collation_server,@@local_infile',
                ('version', 'bind_address', 'character_set_server',
                 'collation_server', 'local_infile'))
            if len(server) != 1:
                raise ValueError('unexpected server metadata rows')
            stage = 'runtime/db/table-metadata'
            tables = metadata_rows(
                "SELECT TABLE_NAME,ENGINE,TABLE_COLLATION FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA='cloudvault' ORDER BY TABLE_NAME",
                ('table_name', 'engine', 'table_collation'))
            stage = 'runtime/db/schema-privileges'
            privileges = metadata_rows(
                "SELECT GRANTEE,PRIVILEGE_TYPE,IS_GRANTABLE FROM information_schema.SCHEMA_PRIVILEGES "
                "WHERE TABLE_SCHEMA='cloudvault' ORDER BY GRANTEE,PRIVILEGE_TYPE",
                ('grantee', 'privilege_type', 'is_grantable'))
            stage = 'runtime/db/logging-configuration'
            logging = metadata_rows(
                "SHOW VARIABLES WHERE Variable_name IN('log_error','log_warnings','general_log','log_output')",
                ('variable_name', 'value'))
            stage = 'runtime/db/service-state'
            service_text = command(['systemctl', 'show', 'mariadb',
                                    '-p', 'ActiveState', '-p', 'SubState']).decode('utf-8')
            service = dict(line.split('=', 1) for line in service_text.splitlines()
                           if line.startswith(('ActiveState=', 'SubState=')))
            selected = {'server': server[0], 'tables': tables, 'schema_privileges': privileges,
                        'logging': logging, 'service': service,
                        'scope': 'Configuration/schema/privilege metadata only; no table data or password hashes.'}
            add('runtime/db/mariadb-metadata.json',
                json.dumps(selected, ensure_ascii=False, indent=2).encode('utf-8') + b'\n',
                {'operation': 'MariaDB local socket; allowlisted metadata queries and service state only'})

        if role == 'app':
            for relative in SOURCE_PATHS:
                stage = 'source/' + relative
                path = REPO / relative
                if path.is_symlink() or not path.is_file():
                    raise FileNotFoundError('required regular source file missing')
                if path.stat().st_size > 8 * 1024 * 1024:
                    raise ValueError('source size limit')
                add('source/' + relative, path.read_bytes(), {'path': str(path)})

            stage = 'git-head'
            add('source-meta/git-head.txt', command(['git', 'rev-parse', 'HEAD'], REPO),
                {'path': str(REPO), 'operation': 'git rev-parse HEAD'})
            stage = 'git-diff-name-status'
            add('source-meta/git-diff-name-status.txt', command([
                'git', 'diff', '--no-ext-diff', '--no-textconv', '--name-status',
                '--', *SOURCE_PATHS
            ], REPO), {'path': str(REPO), 'operation': 'git diff --name-status; allowlist only'})

            for filename in ('trivy-app.json', 'trivy-web.json'):
                stage = 'scan-projection/' + filename
                path = REPO / filename
                if not path.exists():
                    result['missing_optional'].append({'path': str(path), 'reason': 'not_found'})
                    continue
                if path.is_symlink() or not path.is_file():
                    raise ValueError('scan must be a regular file')
                if path.stat().st_size > 64 * 1024 * 1024:
                    raise ValueError('scan size limit')
                raw = path.read_bytes()
                projected = json.dumps(project_scan(json.loads(raw)), ensure_ascii=False,
                                       indent=2).encode('utf-8') + b'\n'
                add('scan-projections/' + filename, projected, {'path': str(path)},
                    representation='allowlisted projection, not the raw original',
                    original_sha256=hashlib.sha256(raw).hexdigest(), original_bytes=len(raw))

        if role in RUNTIME_PATHS:
            container = 'vault-' + role
            stage = 'runtime/' + role + '/selected-inspect'
            selected = json.loads(command(['docker', 'inspect', '--format', INSPECT_FORMAT, container]))
            add('runtime/' + role + '/selected-inspect.json',
                json.dumps(selected, ensure_ascii=False, indent=2).encode('utf-8') + b'\n',
                {'container': container, 'operation': 'docker inspect; selected fields only'})
            for path in RUNTIME_PATHS[role]:
                stage = 'runtime/' + role + path
                data = command(['docker', 'exec', container, 'cat', path])
                if len(data) > 8 * 1024 * 1024:
                    raise ValueError('runtime source size limit')
                add('runtime/' + role + path, data, {'container': container, 'path': path})
    except Exception as exc:
        result['errors'].append({'stage': stage, 'error_type': type(exc).__name__})
    print(json.dumps(result, ensure_ascii=False))

if __name__ == '__main__':
    main()
'''


class CollectionFailure(Exception):
    def __init__(self, stage, error_type):
        self.stage = stage
        self.error_type = error_type
        super().__init__(stage)


def check_selected_content(name, data):
    """Stop before ZIP creation if recognizable secrets appear in selected text."""
    text = data.decode('utf-8')
    if re.search(r'-----BEGIN(?: [A-Z0-9]+)* PRIVATE KEY-----', text):
        raise CollectionFailure(name, 'PRIVATE_KEY_HEADER_REJECTED')
    database_urls = re.finditer(
        r'(?:mysql(?:\+[\w]+)?|mariadb(?:\+[\w]+)?|postgres(?:ql)?(?:\+[\w]+)?)'
        r'://[^\s\x22\x27/]+:([^\s\x22\x27/@]+)@', text, re.IGNORECASE
    )
    for match in database_urls:
        password = match.group(1)
        placeholder = (
            re.fullmatch(r'\$\{[A-Za-z_][A-Za-z0-9_]*\}', password)
            or re.fullmatch(r'\{[A-Za-z_][A-Za-z0-9_]*\}', password)
            or re.fullmatch(r'<[^<>]+>', password)
            or password.lower() in {'change_me', 'changeme', 'replace_me',
                                     'your_password', 'example_password', 'test-only'}
        )
        if not placeholder:
            raise CollectionFailure(name, 'CREDENTIALED_DATABASE_URL_REJECTED')


def collect_role(role, address):
    command = [
        'sudo', '-n', '-H', '-u', 'oneadmin', 'ssh', '-T',
        '-i', '/var/lib/one/.ssh/id_rsa', '-o', 'IdentitiesOnly=yes',
        '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'UserKnownHostsFile=/var/lib/one/.ssh/known_hosts',
        '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=15',
        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4',
        'root@' + address, shlex.join(['python3', '-c', REMOTE, role]),
    ]
    try:
        completed = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, timeout=240)
    except Exception as exc:
        raise CollectionFailure('ssh/' + role, type(exc).__name__) from None
    if completed.returncode:
        raise CollectionFailure('ssh/' + role, 'REMOTE_READ_FAILED')
    try:
        result = json.loads(completed.stdout)
    except Exception as exc:
        raise CollectionFailure('response/' + role, type(exc).__name__) from None
    if result['errors']:
        error = result['errors'][0]
        raise CollectionFailure(role + '/' + error['stage'], error['error_type'])
    for entry in result['files']:
        entry['source']['host'] = address
    for entry in result['missing_optional']:
        entry['host'] = address
    return result


def main():
    os.umask(0o077)
    files = {}
    manifest = {
        'collection_status': 'COMPLETE',
        'scope': 'Read-only source/evidence collection; no deployment or security tests executed.',
        'scan_notice': 'Scan files are allowlisted projections. Their original SHA-256 is recorded separately.',
        'files': [], 'missing_optional': [],
    }
    stage = 'initialization'
    try:
        for role, address in (('app', '172.16.100.4'), ('web', '172.16.100.5'),
                              ('db', '172.16.100.3')):
            stage = 'collect/' + role
            print('COLLECT_' + role.upper() + '_READ_ONLY', flush=True)
            result = collect_role(role, address)
            manifest['missing_optional'].extend(result['missing_optional'])
            for entry in result['files']:
                name = entry['name']
                stage = 'check/' + name
                if (name.startswith('/') or '\\' in name or ':' in name
                        or '..' in Path(name).parts or name in files):
                    raise CollectionFailure(stage, 'INVALID_ARCHIVE_PATH')
                data = base64.b64decode(entry.pop('content_base64'), validate=True)
                check_selected_content(name, data)
                files[name] = data
                entry.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
                manifest['files'].append(entry)

        pairs = [('app/main.py', 'app/srv/main.py'),
                 ('app/requirements.txt', 'app/srv/requirements.txt'),
                 ('web/index.html', 'web/usr/share/nginx/html/index.html'),
                 ('web/style.css', 'web/usr/share/nginx/html/style.css'),
                 ('web/app.js', 'web/usr/share/nginx/html/app.js'),
                 ('web/nginx.conf', 'web/etc/nginx/nginx.conf'),
                 ('web/default.conf.template', 'web/etc/nginx/templates/default.conf.template')]
        manifest['selected_source_runtime_matches'] = [
            {'source': 'source/' + source, 'runtime': 'runtime/' + runtime,
             'equal': files['source/' + source] == files['runtime/' + runtime]}
            for source, runtime in pairs
        ]
        manifest['comparison_scope'] = 'Selected file bytes only; not a complete build provenance attestation.'
        now = datetime.now(timezone.utc)
        manifest['collected_at'] = now.isoformat()
        output = Path.home() / ('cloudvault-integration-inputs-' + now.strftime('%Y%m%dT%H%M%S%fZ') + '.zip')
        stage = 'write-local-zip'
        with ZipFile(output, 'x', compression=ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
            archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        print('COLLECTION_READY', flush=True)
        print('FILES: ' + str(len(files) + 1), flush=True)
        print('OPTIONAL_REPORTS_MISSING: ' + str(len(manifest['missing_optional'])), flush=True)
        print('OUTPUT: ' + str(output), flush=True)
    except CollectionFailure as exc:
        print('COLLECTION_STOPPED', flush=True)
        print('STAGE: ' + exc.stage, flush=True)
        print('ERROR_TYPE: ' + exc.error_type, flush=True)
        raise SystemExit(1)
    except Exception as exc:
        print('COLLECTION_STOPPED', flush=True)
        print('STAGE: ' + stage, flush=True)
        print('ERROR_TYPE: ' + type(exc).__name__, flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
