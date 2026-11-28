import io
from main import create_app

def test_file_isolation(tmp_path):
    app=create_app(dict(TESTING=True,SECRET_KEY='test-only',DATABASE_URL='sqlite:///'+str(tmp_path/'test.db'),STORAGE_DIR=str(tmp_path/'files')))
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
