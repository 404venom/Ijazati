from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from app.database import init_db
from app.routes import auth, employee, manager, rh, chat
from app.utils.security import decode_access_token
import os
import json



app = FastAPI(title="Gestion des congés - Fonction publique marocaine")

# Templates
templates = Jinja2Templates(directory="app/templates")
templates.env.filters["tojson"] = lambda obj: json.dumps(obj)

# Dossier uploads
os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

# Événement de démarrage
@app.on_event("startup")
async def startup():
    await init_db()

# Inclusion des routes (vérifiez que le module manager.py existe)
app.include_router(auth.router)
app.include_router(employee.router)
app.include_router(manager.router)
app.include_router(rh.router)
app.include_router(chat.router)

from fastapi.staticfiles import StaticFiles
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

# Middleware d'authentification
@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    public_paths = ["/auth/login", "/auth/logout", "/uploads"]
    if any(request.url.path.startswith(path) for path in public_paths):
        return await call_next(request)

    token = request.cookies.get("access_token")
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    payload = decode_access_token(token)
    if not payload:
        response = RedirectResponse(url="/auth/login", status_code=303)
        response.delete_cookie("access_token")
        return response

    # Stockage des infos utilisateur
    request.state.user_email = payload.get("email")
    request.state.user_role = payload.get("role")
    request.state.user_id = payload.get("sub")
    return await call_next(request)

# Route racine : redirection selon le rôle
@app.get("/")
async def root(request: Request):
    token = request.cookies.get("access_token")
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)

    payload = decode_access_token(token)
    if not payload:
        return RedirectResponse(url="/auth/login", status_code=303)

    role = payload.get("role")
    if role == "chef_service":
        return RedirectResponse(url="/manager/dashboard", status_code=303)
    elif role in ("rh", "admin"):
        # À remplacer plus tard par /rh/dashboard
        return RedirectResponse(url="/employee/dashboard", status_code=303)
    else:
        return RedirectResponse(url="/employee/dashboard", status_code=303)

# Route /dashboard (compatible avec d'anciens liens)
@app.get("/dashboard")
async def dashboard_redirect(request: Request):
    token = request.cookies.get("access_token")
    if not token:
        return RedirectResponse(url="/auth/login", status_code=303)
    payload = decode_access_token(token)
    if not payload:
        return RedirectResponse(url="/auth/login", status_code=303)
    role = payload.get("role")
    if role == "chef_service":
        return RedirectResponse(url="/manager/dashboard", status_code=303)
    return RedirectResponse(url="/employee/dashboard", status_code=303)