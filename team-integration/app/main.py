import os, uuid, logging
from pathlib import Path
from flask import Flask, request, session, jsonify, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

def create_app(config=None):
    app = Flask(__name__)
    app.config.update(SECRET_KEY=os.getenv('SECRET_KEY'), DATABASE_URL=os.getenv('DATABASE_URL','sqlite:///local.db'), STORAGE_DIR=os.getenv('STORAGE_DIR','uploads'), MAX_CONTENT_LENGTH=25*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.getenv('COOKIE_SECURE','0')=='1')
    app.config['AUTO_CREATE_SCHEMA'] = os.getenv('AUTO_CREATE_SCHEMA', '0') == '1'
    if config: app.config.update(config)
    if not app.secret_key: raise RuntimeError('SECRET_KEY is required')
    root=Path(app.config['STORAGE_DIR']).resolve(); root.mkdir(parents=True,exist_ok=True)
    db=create_engine(app.config['DATABASE_URL'],pool_pre_ping=True)
    if app.config['AUTO_CREATE_SCHEMA']:
        with db.begin() as c:
            c.execute(text('CREATE TABLE IF NOT EXISTS users (id VARCHAR(36) PRIMARY KEY, username VARCHAR(80) UNIQUE NOT NULL, password_hash VARCHAR(255) NOT NULL)'))
            c.execute(text('CREATE TABLE IF NOT EXISTS files (id VARCHAR(36) PRIMARY KEY, owner VARCHAR(36) NOT NULL, name VARCHAR(255) NOT NULL, size BIGINT NOT NULL, FOREIGN KEY(owner) REFERENCES users(id))'))
    logging.basicConfig(level=logging.INFO)
    def audit(action): app.logger.warning('action=%s user=%s',action,session.get('uid','anonymous'))
    def error(msg,status): return jsonify(error=msg),status
    @app.before_request
    def guard():
        if request.method in ('POST','DELETE','PUT','PATCH'):
            if not session.get('csrf') or request.headers.get('X-CSRF-Token') != session['csrf']: return error('Invalid CSRF token',403)
        if request.path.startswith('/api/files') and not session.get('uid'): return error('Login required',401)
    @app.get('/api/session')
    def state():
        session.setdefault('csrf',uuid.uuid4().hex)
        return jsonify(username=session.get('username'),csrf=session['csrf'])
    @app.get('/api/health')
    def health():
        with db.connect() as c: c.execute(text('SELECT 1'))
        return jsonify(status='ok')
    @app.post('/api/register')
    def register():
        data=request.get_json(silent=True); data=data if isinstance(data,dict) else {}; u=data.get('username'); p=data.get('password')
        if not isinstance(u,str) or not isinstance(p,str) or not 3<=len(u)<=80 or not 10<=len(p)<=128 or not u.isascii() or not all(x.isalnum() or x in '_-' for x in u): return error('Use 3-80 ASCII letters/numbers/_/- and password 10-128 characters',400)
        try:
            with db.begin() as c: c.execute(text('INSERT INTO users VALUES (:id,:u,:p)'),dict(id=str(uuid.uuid4()),u=u.lower(),p=generate_password_hash(p)))
        except IntegrityError: return error('Username unavailable',409)
        return jsonify(ok=True),201
    @app.post('/api/login')
    def login():
        data=request.get_json(silent=True); data=data if isinstance(data,dict) else {}; u=data.get('username'); p=data.get('password')
        if not isinstance(u,str) or not isinstance(p,str) or len(u)>80 or len(p)>128: return error('Invalid credentials',401)
        with db.connect() as c: row=c.execute(text('SELECT * FROM users WHERE username=:u'),dict(u=u.lower())).mappings().first()
        if not row or not check_password_hash(row['password_hash'],p): audit('login_failed'); return error('Invalid credentials',401)
        session.clear(); session.update(uid=row['id'],username=row['username'],csrf=uuid.uuid4().hex); audit('login'); return jsonify(ok=True)
    @app.post('/api/logout')
    def logout(): session.clear(); return jsonify(ok=True)
    @app.get('/api/files')
    def listing():
        with db.connect() as c: rows=c.execute(text('SELECT id,name,size FROM files WHERE owner=:u ORDER BY name'),dict(u=session['uid'])).mappings().all()
        return jsonify([dict(r) for r in rows])
    @app.post('/api/files')
    def upload():
        f=request.files.get('file')
        if not f or not f.filename: return error('Select a file',400)
        name=f.filename
        if len(name)>255 or any(x in name for x in ('/','\\','\x00','\r','\n')) or name in ('.','..'): return error('Invalid filename',400)
        fid=str(uuid.uuid4()); path=root/fid
        try:
            f.save(path)
            with db.begin() as c: c.execute(text('INSERT INTO files VALUES (:id,:u,:n,:s)'),dict(id=fid,u=session['uid'],n=name,s=path.stat().st_size))
        except Exception:
            path.unlink(missing_ok=True); raise
        audit('upload'); return jsonify(id=fid),201
    def owned(fid):
        with db.connect() as c: return c.execute(text('SELECT * FROM files WHERE id=:id AND owner=:u'),dict(id=str(fid),u=session['uid'])).mappings().first()
    @app.get('/api/files/<uuid:fid>')
    def download(fid):
        row=owned(fid); path=root/str(fid)
        if not row or not path.is_file(): return error('Not found',404)
        audit('download'); return send_file(path,as_attachment=True,download_name=row['name'],mimetype='application/octet-stream')
    @app.delete('/api/files/<uuid:fid>')
    def delete(fid):
        if not owned(fid): return error('Not found',404)
        with db.begin() as c: c.execute(text('DELETE FROM files WHERE id=:id AND owner=:u'),dict(id=str(fid),u=session['uid']))
        (root/str(fid)).unlink(missing_ok=True); audit('delete'); return jsonify(ok=True)
    @app.errorhandler(413)
    def too_large(e): return error('Request exceeds 25 MiB',413)
    @app.after_request
    def headers(r):
        r.headers['X-Content-Type-Options']='nosniff'; r.headers['Cache-Control']='no-store'; return r
    return app
