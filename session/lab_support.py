"""Shared loopback lab bootstrap and same-origin static serving."""

import secrets

from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, Response
from starlette.staticfiles import StaticFiles

from taqamind.core.persistence import (
    AuthPersistenceRepository,
    SessionContextBinder,
    TenancyRepository,
)


def provision(app, origin, api, auth, *, owner_mode=False, analysis_permissions=()):
    from taqamind.backend.api import COOKIE_NAME

    rid = rem = rpw = None
    from fastapi.testclient import TestClient

    repo = AuthPersistenceRepository()
    tag = secrets.token_hex(5)

    def new_user(conn, label):
        email = label + "-" + tag + "@example.test"
        pwd = secrets.token_urlsafe(24) + "!A7"
        user = repo.create_user_with_password(
            conn, email=email, display_name="Upload " + label, raw_password=pwd
        )
        return user.user_id, email, pwd

    with auth.transaction() as c:
        owner, oid, opw = new_user(c, "bootstrap")
        uid, email, pwd = new_user(c, "factory-owner" if owner_mode else "analyst")
        if not owner_mode:
            rid, rem, rpw = new_user(c, "reviewer")
        org, _, _ = repo.bootstrap_organization(
            c,
            slug="upload-" + tag,
            display_name="TaqaMind Science Lab",
            kms_key_alias="kms/local/upload-lab",
            initial_admin_user_id=owner,
        )
    with TestClient(app, base_url=origin) as client:
        login = client.post(
            "/api/v1/auth/login",
            headers={"Origin": origin},
            json={"identifier": oid, "password": opw, "organization_id": str(org)},
        )
        login.raise_for_status()

        def bind(c):
            return SessionContextBinder.bind_verified_session(
                c, raw_session_token=client.cookies[COOKIE_NAME]
            )

        with api.transaction() as c:
            bind(c)
            fac = TenancyRepository.create_factory(
                c,
                organization_id=org,
                sector_code="food_beverage",
                factory_code="BAKERY1",
                display_name="Bakery Science Lab",
            )
            TenancyRepository.enable_factory_process(
                c,
                organization_id=org,
                factory_id=fac.factory_id,
                sector_code="food_beverage",
                process_code="bakery",
            )
            if owner_mode:
                role = TenancyRepository.create_custom_role(
                    c,
                    role_code="lab_factory_owner",
                    display_name="Lab Factory Owner",
                    permissions=[
                        "tenant:read",
                        "factory:read",
                        "artifact:read",
                        "artifact:create",
                        "dataset:read",
                        "dataset:create",
                        "dataset:update",
                        "ml:read",
                        "ml:execute",
                        "job:read",
                        "job:execute",
                        "job:update",
                        "ml:approve",
                        "analytics:create",
                        "optimization:execute",
                        "integration:execute",
                    ],
                )
            else:
                role = TenancyRepository.create_custom_role(
                    c,
                    role_code="science_analyst",
                    display_name="Science Analyst",
                    permissions=[
                        "tenant:read",
                        "factory:read",
                        "artifact:read",
                        "artifact:create",
                        "dataset:read",
                        "dataset:create",
                        "dataset:update",
                        "ml:read",
                        "ml:execute",
                        "job:read",
                        "job:execute",
                        "job:update",
                        *analysis_permissions,
                    ],
                )
            mid = TenancyRepository.assign_membership(c, user_id=uid, role_id=role)
            TenancyRepository.grant_factory_access(
                c,
                membership_id=mid,
                factory_id=fac.factory_id,
                access_level="admin" if owner_mode else "engineer",
            )
            if not owner_mode:
                role2 = TenancyRepository.create_custom_role(
                    c,
                    role_code="model_reviewer",
                    display_name="Model Reviewer",
                    permissions=[
                        "tenant:read",
                        "factory:read",
                        "artifact:read",
                        "artifact:create",
                        "dataset:read",
                        "ml:read",
                        "ml:approve",
                    ],
                )
                mid2 = TenancyRepository.assign_membership(c, user_id=rid, role_id=role2)
                TenancyRepository.grant_factory_access(
                    c, membership_id=mid2, factory_id=fac.factory_id, access_level="admin"
                )
        response = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": origin, "X-CSRF-Token": login.json()["csrf_token"]},
        )
        response.raise_for_status()
    return org, fac, uid, email, pwd, rem, rpw


def same_origin(app, dist):
    ui = StaticFiles(directory=str(dist))

    async def serve(scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/api/"):
            return await app(scope, receive, send)
        async def send_static(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                headers["X-Frame-Options"] = "DENY"
            await send(message)

        if "." in scope["path"].split("/")[-1]:
            try:
                return await ui(scope, receive, send_static)
            except HTTPException as error:
                if error.status_code != 404:
                    raise
                return await Response(status_code=404)(scope, receive, send_static)
        return await FileResponse(
            dist / "index.html",
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
            },
        )(scope, receive, send_static)

    return serve
