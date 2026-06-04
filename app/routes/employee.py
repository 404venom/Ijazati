from fastapi import APIRouter, Request, Depends, HTTPException, Form, UploadFile, File, Query
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from datetime import date, datetime, timedelta
from typing import Optional
import os
import shutil
import magic

from app.models.user import User
from app.models.leave_request import LeaveRequest
from app.models.attendance import Attendance
from app.utils.auth import get_current_user

router = APIRouter(prefix="/employee", tags=["employee"])
templates = Jinja2Templates(directory="app/templates")

# =============================================================================
# Jours fériés au Maroc (2025-2026)
# =============================================================================
MOROCCAN_HOLIDAYS = {
    date(2025, 1, 1): "Nouvel An",
    date(2025, 1, 11): "Manifeste de l'Indépendance",
    date(2025, 5, 1): "Fête du Travail",
    date(2025, 7, 30): "Fête du Trône",
    date(2025, 8, 14): "Oued Ed-Dahab",
    date(2025, 8, 20): "Révolution du Roi et du Peuple",
    date(2025, 8, 21): "Fête de la Jeunesse",
    date(2025, 11, 6): "Marche Verte",
    date(2025, 11, 18): "Fête de l'Indépendance",
}

# =============================================================================
# Fonction de calcul des jours ouvrés (avec demi-journées et jours fériés)
# =============================================================================
def get_workdays(start_date: date, end_date: date, half_day_start: bool = False, half_day_end: bool = False) -> float:
    total_days = (end_date - start_date).days + 1
    workdays = 0
    for i in range(total_days):
        current = start_date + timedelta(days=i)
        if current.weekday() not in [4, 6] and current not in MOROCCAN_HOLIDAYS:
            workdays += 1
    if half_day_start and workdays > 0:
        workdays -= 0.5
    if half_day_end and workdays > 0:
        workdays -= 0.5
    return max(workdays, 0.0)

# =============================================================================
# Dépendance pour obtenir l'utilisateur connecté
# =============================================================================
async def get_current_employee(request: Request) -> User:
    user = await get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Non authentifié")
    return user

# =============================================================================
# Dashboard employé
# =============================================================================
@router.get("/dashboard", response_class=HTMLResponse)
async def employee_dashboard(request: Request, user: User = Depends(get_current_employee)):
    today = date.today()
    anciennete_years = today.year - user.date_embauche.year
    if (today.month, today.day) < (user.date_embauche.month, user.date_embauche.day):
        anciennete_years -= 1

    recent_requests = await LeaveRequest.find(LeaveRequest.user_id == str(user.id)).sort(-LeaveRequest.created_at).limit(5).to_list()
    total_requests = await LeaveRequest.find({"user_id": str(user.id)}).count()
    approved_count = await LeaveRequest.find({"user_id": str(user.id), "status": "approved"}).count()
    pending_count = await LeaveRequest.find({"user_id": str(user.id), "status": "pending"}).count()
    approval_rate = round((approved_count / total_requests * 100) if total_requests > 0 else 0)

    upcoming_leaves = await LeaveRequest.find({
        "user_id": str(user.id),
        "status": "approved",
        "end_date": {"$gte": today}
    }).sort("start_date").limit(5).to_list()

    return templates.TemplateResponse("employee/dashboard.html", {
        "request": request, "user": user, "anciennete": anciennete_years,
        "recent_requests": recent_requests, "total_requests": total_requests,
        "approved_count": approved_count, "pending_count": pending_count,
        "approval_rate": approval_rate, "upcoming_leaves": upcoming_leaves,
    })

@router.get("/approved-dates")
async def get_approved_dates(user: User = Depends(get_current_employee)):
    approved = await LeaveRequest.find({"user_id": str(user.id), "status": "approved"}).to_list()
    dates = []
    for leave in approved:
        current = leave.start_date
        while current <= leave.end_date:
            dates.append(current.isoformat())
            current += timedelta(days=1)
    return JSONResponse({"dates": dates})

@router.get("/next-holiday")
async def get_next_holiday():
    today = date.today()
    upcoming = [h for h in MOROCCAN_HOLIDAYS.keys() if h >= today]
    next_holiday = min(upcoming) if upcoming else None
    return JSONResponse({"next_holiday": next_holiday.strftime("%d/%m/%Y") if next_holiday else None})

# =============================================================================
# Soldes
# =============================================================================
@router.get("/balances", response_class=HTMLResponse)
async def employee_balances(request: Request, user: User = Depends(get_current_employee)):
    return templates.TemplateResponse("employee/balances.html", {"request": request, "user": user, "now": datetime.now()})

# =============================================================================
# Formulaire de demande (GET)
# =============================================================================
@router.get("/request", response_class=HTMLResponse)
async def leave_request_form(request: Request, user: User = Depends(get_current_employee)):
    return templates.TemplateResponse("employee/request_form.html", {"request": request, "user": user})

# =============================================================================
# Calcul des jours ouvrés (API)
# =============================================================================
@router.get("/calculate-days")
async def calculate_workdays_endpoint(
    start: str = Query(...), end: str = Query(...),
    half_start: bool = Query(False), half_end: bool = Query(False),
    user: User = Depends(get_current_employee)
):
    start_date = date.fromisoformat(start)
    end_date = date.fromisoformat(end)
    workdays = get_workdays(start_date, end_date, half_start, half_end)
    return JSONResponse({"workdays": workdays})

# =============================================================================
# Vérification de conflit
# =============================================================================
@router.get("/check-conflict")
async def check_conflict(start_date: str = Query(...), end_date: str = Query(...), user: User = Depends(get_current_employee)):
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    conflicts = await LeaveRequest.find({
        "user_id": str(user.id), "status": "approved",
        "start_date": {"$lte": end}, "end_date": {"$gte": start}
    }).to_list()
    if conflicts:
        conflict = conflicts[0]
        return JSONResponse({
            "has_conflict": True,
            "message": f"⚠️ Conflit avec un congé approuvé du {conflict.start_date} au {conflict.end_date} ({conflict.leave_type})"
        })
    return JSONResponse({"has_conflict": False, "message": ""})

# =============================================================================
# Traitement de la demande (POST)
# =============================================================================
@router.post("/request")
async def submit_leave_request(
    request: Request, user: User = Depends(get_current_employee),
    leave_type: str = Form(...), start_date: str = Form(...), end_date: str = Form(...),
    reason: str = Form(...), remarks: Optional[str] = Form(None),
    half_day_start: bool = Form(False), half_day_end: bool = Form(False),
    medical_certificate: UploadFile = File(None), due_date: Optional[str] = Form(None),
    event_type: Optional[str] = Form(None), unpaid_justification: Optional[str] = Form(None),
    attachment: UploadFile = File(None)
):
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        return templates.TemplateResponse("employee/partials/error.html", {"error": "Format de date invalide"}, status_code=400)
    if start > end:
        return templates.TemplateResponse("employee/partials/error.html", {"error": "La date de début doit être antérieure à la date de fin"}, status_code=400)

    workdays = get_workdays(start, end, half_day_start, half_day_end)

    if leave_type == "annual" and workdays > user.annual_leave_remaining:
        return templates.TemplateResponse("employee/partials/error.html", {"error": f"Solde annuel insuffisant. Restant : {user.annual_leave_remaining} jours"}, status_code=400)
    if leave_type == "sick" and workdays > user.sick_leave_remaining:
        return templates.TemplateResponse("employee/partials/error.html", {"error": f"Solde maladie insuffisant. Restant : {user.sick_leave_remaining} jours"}, status_code=400)
    if leave_type == "seniority" and workdays > user.seniority_leave_remaining:
        return templates.TemplateResponse("employee/partials/error.html", {"error": f"Solde ancienneté insuffisant. Restant : {user.seniority_leave_remaining} jours"}, status_code=400)
    if leave_type == "exceptional" and workdays > user.exceptional_leave_remaining:
        return templates.TemplateResponse("employee/partials/error.html", {"error": f"Solde exceptionnel insuffisant. Restant : {user.exceptional_leave_remaining} jours"}, status_code=400)

    if leave_type == "sick" and not medical_certificate:
        return templates.TemplateResponse("employee/partials/error.html", {"error": "Un certificat médical est obligatoire pour un congé maladie"}, status_code=400)
    if leave_type == "maternity" and not medical_certificate:
        return templates.TemplateResponse("employee/partials/error.html", {"error": "Un certificat médical est obligatoire pour le congé maternité"}, status_code=400)
    if leave_type == "unpaid" and not unpaid_justification:
        return templates.TemplateResponse("employee/partials/error.html", {"error": "Veuillez fournir une justification pour un congé sans solde"}, status_code=400)

    def save_file(uploaded_file: UploadFile, prefix: str) -> Optional[str]:
        if not uploaded_file or not uploaded_file.filename:
            return None
        header = uploaded_file.file.read(1024)
        uploaded_file.file.seek(0)
        mime = magic.from_buffer(header, mime=True)
        if mime not in ["application/pdf", "image/jpeg", "image/png"]:
            raise HTTPException(400, "Type de fichier non autorisé (PDF, JPG, PNG uniquement)")
        uploaded_file.file.seek(0, 2)
        size = uploaded_file.file.tell()
        uploaded_file.file.seek(0)
        if size > 5 * 1024 * 1024:
            raise HTTPException(400, "Le fichier ne doit pas dépasser 5 Mo")
        safe_filename = f"{prefix}_{user.id}_{int(datetime.now().timestamp())}_{uploaded_file.filename}"
        upload_dir = "uploads/"
        os.makedirs(upload_dir, exist_ok=True)
        file_path = os.path.join(upload_dir, safe_filename)
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(uploaded_file.file, buffer)
        return safe_filename

    medical_filename = attachment_filename = None
    try:
        medical_filename = save_file(medical_certificate, "medical")
        attachment_filename = save_file(attachment, "attachment")
    except HTTPException as e:
        return templates.TemplateResponse("employee/partials/error.html", {"error": e.detail}, status_code=400)

    due_date_obj = date.fromisoformat(due_date) if due_date else None
    leave_req = LeaveRequest(
        user_id=str(user.id), user_email=user.email, user_fullname=f"{user.prenom} {user.nom}",
        leave_type=leave_type, start_date=start, end_date=end, number_of_days=workdays,
        reason=reason, remarks=remarks, half_day_start=half_day_start, half_day_end=half_day_end,
        medical_certificate_filename=medical_filename, due_date=due_date_obj,
        event_type=event_type, unpaid_justification=unpaid_justification,
        attachment_filename=attachment_filename, status="pending"
    )
    await leave_req.insert()
    return templates.TemplateResponse("employee/partials/request_success.html", {
        "request": request, "leave_type": leave_type, "start_date": start, "end_date": end, "days": workdays
    })

# =============================================================================
# Mes demandes (avec pagination et filtres)
# =============================================================================
@router.get("/my-requests", response_class=HTMLResponse)
async def my_requests(
    request: Request, user: User = Depends(get_current_employee),
    status: Optional[str] = Query(None), leave_type: Optional[str] = Query(None),
    page: int = Query(1, ge=1), per_page: int = Query(10, ge=1, le=50)
):
    filter_criteria = {"user_id": str(user.id)}
    if status and status in ["pending", "approved", "rejected"]:
        filter_criteria["status"] = status
    if leave_type:
        filter_criteria["leave_type"] = leave_type

    total_count = await LeaveRequest.find(filter_criteria).count()
    total_pages = (total_count + per_page - 1) // per_page
    skip = (page - 1) * per_page
    requests_list = await LeaveRequest.find(filter_criteria).sort(-LeaveRequest.created_at).skip(skip).limit(per_page).to_list()

    requests_data = []
    for req in requests_list:
        requests_data.append({
            "id": str(req.id), "leave_type": req.leave_type,
            "start_date": req.start_date.isoformat(), "end_date": req.end_date.isoformat(),
            "number_of_days": req.number_of_days,
            "half_day_start": getattr(req, "half_day_start", False),
            "half_day_end": getattr(req, "half_day_end", False),
            "created_at": req.created_at.isoformat(), "reason": req.reason,
            "remarks": getattr(req, "remarks", None),
            "medical_certificate_filename": getattr(req, "medical_certificate_filename", None),
            "attachment_filename": getattr(req, "attachment_filename", None),
            "due_date": req.due_date.isoformat() if hasattr(req, "due_date") and req.due_date else None,
            "event_type": getattr(req, "event_type", None),
            "unpaid_justification": getattr(req, "unpaid_justification", None),
            "status": req.status,
        })

    pending_count = await LeaveRequest.find({"user_id": str(user.id), "status": "pending"}).count()
    approved_count = await LeaveRequest.find({"user_id": str(user.id), "status": "approved"}).count()
    rejected_count = await LeaveRequest.find({"user_id": str(user.id), "status": "rejected"}).count()

    return templates.TemplateResponse("employee/my_requests.html", {
        "request": request, "user": user, "requests": requests_list, "requests_data": requests_data,
        "current_status": status, "current_leave_type": leave_type, "current_page": page,
        "total_pages": total_pages, "total_count": total_count,
        "pending_count": pending_count, "approved_count": approved_count, "rejected_count": rejected_count,
    })

# =============================================================================
# Calendrier personnel
# =============================================================================
@router.get("/calendar", response_class=HTMLResponse)
async def personal_calendar(request: Request, user: User = Depends(get_current_employee)):
    approved_leaves = await LeaveRequest.find({"user_id": str(user.id), "status": "approved"}).to_list()
    events = []
    color_map = {
        "annual": "#3b82f6", "sick": "#10b981", "seniority": "#f59e0b",
        "exceptional": "#8b5cf6", "unpaid": "#6b7280", "maternity": "#ec4898"
    }
    for leave in approved_leaves:
        events.append({
            "title": f"{leave.leave_type} ({leave.number_of_days}j)",
            "start": leave.start_date.isoformat(), "end": leave.end_date.isoformat(),
            "color": color_map.get(leave.leave_type, "#3b82f6"), "textColor": "#ffffff",
            "extendedProps": {
                "type": leave.leave_type, "days": leave.number_of_days, "reason": leave.reason,
                "remarks": leave.remarks, "half_day_start": getattr(leave, "half_day_start", False),
                "half_day_end": getattr(leave, "half_day_end", False),
                "medical_certificate": leave.medical_certificate_filename,
                "attachment": leave.attachment_filename, "created_at": leave.created_at.isoformat(),
                "status": leave.status
            }
        })
    holidays = [{"title": h_name, "start": h_date.isoformat(), "end": h_date.isoformat(),
                 "color": "#f3f4f6", "textColor": "#4b5563", "display": "background", "allDay": True}
                for h_date, h_name in MOROCCAN_HOLIDAYS.items()]
    return templates.TemplateResponse("employee/calendar.html", {"request": request, "user": user, "events": events, "holidays": holidays})

# =============================================================================
# Profil
# =============================================================================
@router.get("/profile", response_class=HTMLResponse)
async def profile_page(request: Request, user: User = Depends(get_current_employee)):
    return templates.TemplateResponse("employee/profile.html", {"request": request, "user": user})

@router.post("/profile")
async def update_profile(request: Request, user: User = Depends(get_current_employee),
                         phone: Optional[str] = Form(None), address: Optional[str] = Form(None),
                         avatar: UploadFile = File(None)):
    if phone is not None:
        user.phone = phone.strip() if phone else None
    if address is not None:
        user.address = address.strip() if address else None
    if avatar and avatar.filename:
        header = await avatar.read(1024)
        await avatar.seek(0)
        mime = magic.from_buffer(header, mime=True)
        if mime not in ["image/jpeg", "image/png"]:
            return RedirectResponse(url="/employee/profile?error=Format+non+supporté+(JPEG+ou+PNG)", status_code=303)
        await avatar.seek(0, 2)
        size = await avatar.tell()
        await avatar.seek(0)
        if size > 2 * 1024 * 1024:
            return RedirectResponse(url="/employee/profile?error=L'image+ne+doit+pas+dépasser+2+Mo", status_code=303)
        if user.avatar_filename:
            old_path = f"uploads/{user.avatar_filename}"
            if os.path.exists(old_path):
                os.remove(old_path)
        ext = avatar.filename.split('.')[-1]
        safe_filename = f"avatar_{user.id}_{int(datetime.now().timestamp())}.{ext}"
        file_path = f"uploads/{safe_filename}"
        with open(file_path, "wb") as f:
            shutil.copyfileobj(avatar.file, f)
        user.avatar_filename = safe_filename
    await user.save()
    return RedirectResponse(url="/employee/profile?success=Profil+mis+à+jour", status_code=303)

@router.post("/change-password")
async def change_password(request: Request, user: User = Depends(get_current_employee),
                          current_password: str = Form(...), new_password: str = Form(...),
                          confirm_password: str = Form(...)):
    if new_password != confirm_password:
        return RedirectResponse(url="/employee/profile?error=Les+nouveaux+mots+de+passe+ne+correspondent+pas", status_code=303)
    if len(new_password) < 6:
        return RedirectResponse(url="/employee/profile?error=Le+mot+de+passe+doit+contenir+au+moins+6+caractères", status_code=303)
    if not user.verify_password(current_password):
        return RedirectResponse(url="/employee/profile?error=Mot+de+passe+actuel+incorrect", status_code=303)
    user.password_hash = User.hash_password(new_password)
    await user.save()
    return RedirectResponse(url="/employee/profile?success=Mot+de+passe+modifié+avec+succès", status_code=303)

# =============================================================================
# Pointage (check‑in / check‑out)
# =============================================================================
@router.post("/check-in")
async def check_in(user: User = Depends(get_current_employee)):
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    open_session = await Attendance.find_one(
        Attendance.user_id == str(user.id),
        Attendance.check_in >= today_start,
        Attendance.check_out == None
    )
    if open_session:
        return JSONResponse({"error": "Vous êtes déjà enregistré (check‑out non effectué)"}, status_code=400)
    attendance = Attendance(
        user_id=str(user.id), user_email=user.email, user_fullname=f"{user.prenom} {user.nom}",
        check_in=datetime.now()
    )
    await attendance.insert()
    return JSONResponse({"status": "success", "message": f"Check‑in enregistré à {attendance.check_in.strftime('%H:%M')}"})

@router.post("/check-out")
async def check_out(user: User = Depends(get_current_employee)):
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    attendance = await Attendance.find_one(
        Attendance.user_id == str(user.id),
        Attendance.check_in >= today_start,
        Attendance.check_out == None
    )
    if not attendance:
        return JSONResponse({"error": "Aucun check‑in ouvert aujourd'hui"}, status_code=400)
    attendance.check_out = datetime.now()
    attendance.duration_minutes = int((attendance.check_out - attendance.check_in).total_seconds() / 60)
    await attendance.save()
    return JSONResponse({"status": "success", "message": f"Check‑out à {attendance.check_out.strftime('%H:%M')} – durée {attendance.duration_minutes} minutes"})

@router.get("/attendance-status")
async def attendance_status(user: User = Depends(get_current_employee)):
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    open_session = await Attendance.find_one(
        Attendance.user_id == str(user.id),
        Attendance.check_in >= today_start,
        Attendance.check_out == None
    )
    if open_session:
        return JSONResponse({"checked_in": True, "since": open_session.check_in.isoformat()})
    return JSONResponse({"checked_in": False})

# =============================================================================
# Annulation d'une demande
# =============================================================================
@router.delete("/request/{request_id}")
async def cancel_request(request_id: str, user: User = Depends(get_current_employee)):
    leave_req = await LeaveRequest.get(request_id)
    if not leave_req or leave_req.user_id != str(user.id):
        return HTMLResponse("<div class='text-red-600'>Demande non trouvée</div>", status_code=404)
    if leave_req.status != "pending":
        return HTMLResponse("<div class='text-red-600'>Seules les demandes en attente peuvent être annulées</div>", status_code=400)
    await leave_req.delete()
    return HTMLResponse("<div class='text-green-600'>Demande annulée avec succès</div>")