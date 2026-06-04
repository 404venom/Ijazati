from fastapi import APIRouter, Request, HTTPException, Response, Form, Depends
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from app.models.user import User
from app.utils.security import create_access_token, decode_access_token
from datetime import timedelta
from app.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])
templates = Jinja2Templates(directory="app/templates")

@router.get("/login")
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@router.post("/login")
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    response: Response = None
):
    user = await User.find_one(User.email == email)

    if not user or not user.verify_password(password):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Email ou mot de passe incorrect"}
        )

    if not user.is_active:
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Compte désactivé, contactez l'administrateur"}
        )

    access_token = create_access_token(
        data={
            "sub": str(user.id),
            "email": user.email,
            "role": user.role
        },
        expires_delta=timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )
    )

    # Redirection selon le rôle
    if user.role == "agent":
        redirect_url = "/employee/dashboard"

    elif user.role == "chef_service":
        redirect_url = "/manager/dashboard"

    elif user.role in ["rh", "admin"]:
        redirect_url = "/rh/dashboard"

    else:
        raise HTTPException(status_code=403, detail="Rôle invalide")

    redirect_response = RedirectResponse(
        url=redirect_url,
        status_code=303
    )

    redirect_response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        samesite="lax"
    )

    return redirect_response

@router.get("/logout")
async def logout():
    response = RedirectResponse(url="/auth/login")
    response.delete_cookie("access_token")
    return response