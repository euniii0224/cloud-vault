import importlib.util
import io
from pathlib import Path
import sys


# The root CI also collects this directory with PYTHONPATH=app.  Resolve the
# integration snapshot explicitly so these tests never exercise the root app.
_app_path = Path(__file__).resolve().parents[1] / "app" / "main.py"
_app_spec = importlib.util.spec_from_file_location(
    "cloudvault_integration_app_under_test", _app_path
)
if _app_spec is None or _app_spec.loader is None:
    raise ImportError(f"Cannot load integration app: {_app_path}")
_app_module = importlib.util.module_from_spec(_app_spec)
sys.modules[_app_spec.name] = _app_module
_app_spec.loader.exec_module(_app_module)
create_app = _app_module.create_app

def test_file_isolation(tmp_path):
    app=create_app(dict(TESTING=True,AUTO_CREATE_SCHEMA=True,SECRET_KEY='test-only',DATABASE_URL='sqlite:///'+str(tmp_path/'test.db'),STORAGE_DIR=str(tmp_path/'files')))
    a=app.test_client(); b=app.test_client()
    def token(c): return {'X-CSRF-Token':c.get('/api/session').json['csrf']}
    def login(c,u):
        data=dict(username=u,password='test-password-123')
        assert c.post('/api/register',json=data,headers=token(c)).status_code==201
        assert c.post('/api/login',json=data,headers=token(c)).status_code==200
    assert a.get('/api/files').status_code==401
    login(a,'alice'); login(b,'bob')
    assert a.post('/api/files',data={}).status_code==403
    r=a.post('/api/files',data={'file':(io.BytesIO(b'hello'),'hello.txt')},headers=token(a)); assert r.status_code==201
    path='/api/files/'+r.json['id']
    assert a.get(path).data==b'hello'
    assert b.get(path).status_code==404
    assert b.delete(path,headers=token(b)).status_code==404
    assert b.get('/api/files').json==[]
    assert a.delete(path,headers=token(a)).status_code==200
    assert a.get(path).status_code==404

def test_path_traversal(tmp_path):
    app = create_app(dict(
        TESTING=True,AUTO_CREATE_SCHEMA=True,
        SECRET_KEY='test-only',
        DATABASE_URL='sqlite:///' + str(tmp_path / 'test.db'),
        STORAGE_DIR=str(tmp_path / 'files')
    ))

    client = app.test_client()

    def token():
        return {
            'X-CSRF-Token': client.get('/api/session').json['csrf']
        }

    credentials = dict(
        username='alice',
        password='test-password-123'
    )

    assert client.post(
        '/api/register',
        json=credentials,
        headers=token()
    ).status_code == 201

    assert client.post(
        '/api/login',
        json=credentials,
        headers=token()
    ).status_code == 200

    for filename in (
        '../traversal.txt',
        '..\\traversal.txt',
        '/tmp/traversal.txt',
        '..'
    ):
        boundary = 'SecurityTestBoundary'
        escaped_filename = filename.replace('\\', '\\\\')

        body = (
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; '
            f'name="file"; filename="{escaped_filename}"\r\n'
            f'Content-Type: application/octet-stream\r\n'
            f'\r\n'
            f'test\r\n'
            f'--{boundary}--\r\n'
    ).encode('utf-8')

        response = client.post(
            '/api/files',
            data=body,
            content_type=f'multipart/form-data; boundary={boundary}',
            headers=token()
        )

        assert response.status_code == 400, (
            f'filename={filename!r}, '
            f'status={response.status_code}, '
            f'response={response.get_data(as_text=True)}'
        )

        assert response.json['error'] == 'Invalid filename'
    assert client.get('/api/files').json == []
    assert list((tmp_path / 'files').iterdir()) == []
    assert not (tmp_path / 'traversal.txt').exists()


def test_upload_size_limit(tmp_path):
    app = create_app(dict(
        TESTING=True,AUTO_CREATE_SCHEMA=True,
        SECRET_KEY='test-only',
        DATABASE_URL='sqlite:///' + str(tmp_path / 'test.db'),
        STORAGE_DIR=str(tmp_path / 'files')
    ))

    client = app.test_client()

    def token():
        return {
            'X-CSRF-Token': client.get('/api/session').json['csrf']
        }

    credentials = dict(
        username='alice',
        password='test-password-123'
    )

    assert client.post(
        '/api/register',
        json=credentials,
        headers=token()
    ).status_code == 201

    assert client.post(
        '/api/login',
        json=credentials,
        headers=token()
    ).status_code == 200

    response = client.post(
        '/api/files',
        data={
            'file': (
                io.BytesIO(b'A' * (30 * 1024 * 1024)),
                'large.txt'
            )
        },
        headers=token()
    )

    assert response.status_code == 413
    assert response.json['error'] == 'Request exceeds 25 MiB'
    assert client.get('/api/files').json == []
    assert list((tmp_path / 'files').iterdir()) == []
