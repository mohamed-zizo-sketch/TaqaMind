from pathlib import Path
import os,sys,hashlib,ssl,secrets
os.environ['TAQAMIND_UPLOAD_PROFILE']='bakery_science'
import uvicorn
from starlette.staticfiles import StaticFiles
from starlette.responses import FileResponse
from taqamind.backend.postgres_app import create_postgres_app
from taqamind.backend.api import COOKIE_NAME
from taqamind.core.persistence import AuthPersistenceRepository,SessionContextBinder,TenancyRepository,Database,DatabaseConfig,DatabaseRole
home=Path(__file__).resolve().parent
os.chdir(home.parent)
dbfile=str(home/"api.env")
if not __debug__:
    raise RuntimeError('Local lab guards require normal Python mode')
command = sys.argv[1]
if command not in ('init','setup','worker','scanner','serve','guide','owner-setup','owner-serve'):
    raise SystemExit('Unknown local lab command')
owner_mode = command in ('owner-setup','owner-serve')
pins = home/'owner.scopes'
os.environ.pop('TQ_LOCAL_OWNER_SCOPES', None)
if owner_mode and pins.exists():
    os.environ['TQ_LOCAL_OWNER_SCOPES'] = ','.join(pins.read_text().splitlines())
port=4199 if sys.argv[1]=="guide" else 4198
origin=f"https://127.0.0.1:{port}"
cert=Path("C:/Temp/tq-product-preassembly/private/academic.crt")
assert hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()=="67496548b1b77760b068accd23cbfae57171b0ee6afe18048dc3564b6f85f80a"
for k in tuple(os.environ):
    if k.startswith("TAQAMIND_BACKEND_"): del os.environ[k]
key=home/'runtime.key'
if not key.exists() and sys.argv[1]=='init':
    with key.open('x') as f:f.write(secrets.token_hex(32))
os.environ.update(TAQAMIND_BACKEND_BROWSER_ORIGIN=origin,TAQAMIND_BACKEND_DATABASE_ENV_FILE=dbfile,TAQAMIND_BACKEND_ENVIRONMENT='local_database_verification',TAQAMIND_UPLOAD_PROFILE='bakery_science',TAQAMIND_BACKEND_ENABLE_SCOPED_SCIENCE="1",TAQAMIND_BACKEND_LOCAL_SCANNER_SPOOL=str(home/"spool"),TAQAMIND_BACKEND_LOCAL_PREPARATION_SCRATCH=str(home/"prep"),TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT=str(home/'private-store'))
def db(role):
    cfg=DatabaseConfig.from_env(role=role,env_file=dbfile)
    assert (cfg.host,cfg.port,cfg.database)==('127.0.0.1',55442,'taqamind')
    return Database(cfg)
if sys.argv[1] in ('scanner','worker'):
    from taqamind.backend.scientific_runtime import main
    os.environ.update(TAQAMIND_BACKEND_DATABASE_ENV_FILE=str(home/(sys.argv[1]+".env")), TAQAMIND_BACKEND_LOCAL_WORKER_SCRATCH=str(home/"worker-scratch"))
    main()
    sys.exit()
os.environ["TAQAMIND_BACKEND_REQUEST_KEY"]=key.read_text()
api=db(DatabaseRole.APPLICATION)
with api.read_transaction() as c:
    assert c.exec_driver_sql("SHOW server_version_num").scalar_one()=="170012"
if sys.argv[1]=="init":
    from taqamind.core.persistence import SigningKeyLifecycleManager,ScientificCatalogReconciler
    dbfile=str(home.parent/".env")
    with db(DatabaseRole.MAINTENANCE) as maintenance,maintenance.transaction() as c:SigningKeyLifecycleManager.initialize_key(c)
    with db(DatabaseRole.MIGRATOR) as migrator,migrator.transaction() as c:
        c.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        ScientificCatalogReconciler.sync_to_database(c)
    sys.exit()
app=create_postgres_app()
label = sys.argv[2] if len(sys.argv)>2 else ('FactoryOwner' if owner_mode else 'LOGIN')
if not label.isascii() or not label.replace('-','').replace('_','').isalnum():
    raise SystemExit('Invalid local lab account label')
account=home/(label+'.txt')
if command in ('setup','owner-setup'):
    if owner_mode and label not in ('FactoryOwner','QA91','QA92'):
        raise SystemExit('Unknown owner lab')
    from fastapi.testclient import TestClient
    assert not account.exists()
    auth=db(DatabaseRole.AUTH)
    repo=AuthPersistenceRepository()
    tag=secrets.token_hex(5)
    def new_user(conn,label):
        email=label+'-'+tag+'@example.test'
        pwd=secrets.token_urlsafe(24)+'!A7'
        user=repo.create_user_with_password(conn,email=email,display_name='Upload '+label,raw_password=pwd)
        return user.user_id,email,pwd
    with auth.transaction() as c:
        owner,oid,opw=new_user(c,'bootstrap')
        uid,email,pwd=new_user(c,'factory-owner' if owner_mode else 'analyst')
        if not owner_mode:
            rid,rem,rpw=new_user(c,'reviewer')
        org,_,_=repo.bootstrap_organization(c,slug='upload-'+tag,display_name="TaqaMind Science Lab",kms_key_alias='kms/local/upload-lab',initial_admin_user_id=owner)
    with TestClient(app,base_url=origin) as client:
        login=client.post('/api/v1/auth/login',headers={'Origin':origin},json={'identifier':oid,'password':opw,'organization_id':str(org)})
        assert login.status_code==200,login.status_code
        def bind(c):
            return SessionContextBinder.bind_verified_session(c,raw_session_token=client.cookies[COOKIE_NAME])
        with api.transaction() as c:
            bind(c)
            fac=TenancyRepository.create_factory(c,organization_id=org,sector_code='food_beverage',factory_code='BAKERY1',display_name='Bakery Science Lab')
            TenancyRepository.enable_factory_process(c,organization_id=org,factory_id=fac.factory_id,sector_code='food_beverage',process_code='bakery')
            if owner_mode:
                role=TenancyRepository.create_custom_role(c,role_code='lab_factory_owner',display_name='Lab Factory Owner',permissions=['tenant:read','factory:read','artifact:read','artifact:create','dataset:read','dataset:create','dataset:update','ml:read','ml:execute','job:read','job:execute','job:update','ml:approve','analytics:create','optimization:execute','integration:execute'])
            else:
                role=TenancyRepository.create_custom_role(c,role_code='science_analyst',display_name='Science Analyst',permissions=['tenant:read','factory:read','artifact:read','artifact:create','dataset:read','dataset:create','dataset:update','ml:read','ml:execute','job:read','job:execute','job:update'])
            mid=TenancyRepository.assign_membership(c,user_id=uid,role_id=role)
            TenancyRepository.grant_factory_access(c,membership_id=mid,factory_id=fac.factory_id,access_level='admin' if owner_mode else 'engineer')
            if not owner_mode:
                role2=TenancyRepository.create_custom_role(c,role_code='model_reviewer',display_name='Model Reviewer',permissions=['tenant:read','factory:read','artifact:read','artifact:create','dataset:read','ml:read','ml:approve'])
                mid2=TenancyRepository.assign_membership(c,user_id=rid,role_id=role2)
                TenancyRepository.grant_factory_access(c,membership_id=mid2,factory_id=fac.factory_id,access_level='admin')
        if owner_mode:
            with pins.open('a') as pf:
                print(f'{org}/{fac.factory_id}/{uid}', file=pf)
        with account.open('x') as f:
            f.write(f"URL: {origin}/login\nMode: Live API\nOrganization ID: {org}\nEmail: {email}\nPassword: {pwd}\nFactory: Bakery Science Lab\nFactory ID: {fac.factory_id}\nRole: {'lab_factory_owner' if owner_mode else 'science_analyst'}\nTask: pre_production_waste_kg (bakery)\nLocal testing only. No sensitive files.\n")
        if not owner_mode:
            with account.with_name(account.stem+'-reviewer.txt').open("x") as f:
                f.write(f"URL: {origin}/login\nMode: Live API\nOrganization ID: {org}\nEmail: {rem}\nPassword: {rpw}\nFactory ID: {fac.factory_id}\nRole: model_reviewer\nIndependent review only.\n")
        import csv
        dest=home/account.stem
        dest.mkdir()
        for name in ['synthetic-bakery-training.csv','synthetic-bakery-known-records.csv']:
            rows=list(csv.reader((cert.parent/'bakery'/name).read_text(encoding='utf-8-sig').splitlines()))
            assert rows[0][0]=='factory_id'
            for row in rows[1:]: row[0]=str(fac.factory_id)
            with (dest/name).open('x',encoding='utf-8',newline='') as out:csv.writer(out).writerows(rows)
        print("Provisioned" ,client.post('/api/v1/auth/logout',headers={'Origin':origin,'X-CSRF-Token':login.json()['csrf_token']}).status_code)
    sys.exit()
api.dispose()
assert account.exists()
dist=Path('frontend/dist')
if command in ('guide','owner-serve'):
    from local_copilot import install
    install(app,home/'guide.enabled')
ui=StaticFiles(directory=str(dist))
async def serve(scope,receive,send):
    if scope["type"]!="http" or scope["path"].startswith("/api/"):
        return await app(scope,receive,send)
    if "." in scope["path"].split("/")[-1]:
        return await ui(scope,receive,send)
    return await FileResponse(dist/"index.html",headers={"Cache-Control":"no-store","X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'self'"})(scope,receive,send)
uvicorn.run(serve,host='127.0.0.1',port=port,ssl_certfile=str(cert),ssl_keyfile=str(cert.with_suffix('.key')),access_log=False,log_level='warning',proxy_headers=False)
