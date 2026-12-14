import secrets,sys,subprocess,socket
from pathlib import Path
from dotenv import dotenv_values
with socket.socket() as sock:sock.bind(('127.0.0.1',55442))
b=Path(sys.argv[1])
admin=secrets.token_urlsafe(32)
for file in ['.env','.env.test']:
 vals=dotenv_values(Path('C:/Temp/tqa1212')/file)
 for k in vals:
  if k.endswith('_PASSWORD'): vals[k]=admin if k=='POSTGRES_PASSWORD' else secrets.token_urlsafe(32)
 vals['POSTGRES_PORT']='55442'
 with open(file,'x') as f:f.write(''.join(f'{k}={v}\n' for k,v in vals.items()))
 if file=='.env':
  for svc,roles in [('api',['AUTH','APP','SCANNER']),('worker',['WORKER']),('scanner',['SCANNER'])]:
   with open('session/'+svc+'.env','x') as f:
    for k,v in vals.items():
     if k.endswith(('_USER','_PASSWORD')) and not any(k.startswith('DB_'+r+'_') for r in roles):continue
     f.write(f'{k}={v}\n')
f=Path('session/init.pass')
f.write_text(admin+'\n')
try:subprocess.run([b/'initdb','-D','session/pg','-U','taqamind_admin','-A','scram-sha-256','-E','UTF8','--locale=C','--pwfile=session/init.pass'],check=True)
finally:f.unlink()
subprocess.run([b/'pg_ctl','-D','session/pg','-l','session/pg.log','-o','-h 127.0.0.1 -p 55442','-w','start'],check=True)
