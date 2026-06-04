from fastapi import APIRouter, Request, Depends, HTTPException, Form, Query
from fastapi.responses import HTMLResponse, StreamingResponse, FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from datetime import date, datetime, timedelta
from typing import Optional, List, Dict, Any
import io
import calendar
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
import xlsxwriter
from reportlab.lib.pagesizes import landscape, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from openpyxl import Workbook
from fastapi.responses import StreamingResponse

from app.models.user import User
from app.models.leave_request import LeaveRequest
from app.models.attendance import Attendance
from app.utils.auth import get_current_user

router = APIRouter(prefix="/rh", tags=["rh"])
templates = Jinja2Templates(directory="app/templates")

# Dépendance pour vérifier que l'utilisateur est RH ou admin
async def get_rh_user(request: Request) -> User:
    user = await get_current_user(request)
    if not user or user.role not in ["rh", "admin"]:
        raise HTTPException(status_code=403, detail="Accès réservé au RH / Admin")
    return user

# ----------------------------------------------------------------------
# Dashboard RH - vue d'ensemble
# ----------------------------------------------------------------------
@router.get("/dashboard", response_class=HTMLResponse)
async def rh_dashboard(request: Request, rh: User = Depends(get_rh_user)):
    # Nombre total d'utilisateurs actifs
    total_users = await User.find({"is_active": True}).count()
    
    # Demandes en attente de validation (tous services)
    pending_requests = await LeaveRequest.find({"status": "pending"}).count()
    
    # Congés approuvés ce mois-ci
    today = date.today()
    first_day = date(today.year, today.month, 1)
    if today.month == 12:
        next_month = date(today.year+1, 1, 1)
    else:
        next_month = date(today.year, today.month+1, 1)
    approved_this_month = await LeaveRequest.find({
        "status": "approved",
        "start_date": {"$gte": first_day, "$lt": next_month}
    }).count()
    
    # Taux d'absentéisme global (jours de congé approuvés / (nb employés * 22 jours ouvrés par mois))
    # Approximation : sur le mois en cours
    total_workdays = total_users * 22  # 22 jours ouvrés moyens
    if total_workdays > 0:
        absenteeism_rate = (approved_this_month / total_workdays) * 100
    else:
        absenteeism_rate = 0
    
    return templates.TemplateResponse("rh/dashboard.html", {
        "request": request,
        "rh": rh,
        "total_users": total_users,
        "pending_requests": pending_requests,
        "approved_this_month": approved_this_month,
        "absenteeism_rate": round(absenteeism_rate, 2)
    })

@router.get("/dashboard-data")
async def get_dashboard_data(rh: User = Depends(get_rh_user)):
    today = date.today()
    start_of_today = datetime.combine(today, datetime.min.time())
    end_of_today = datetime.combine(today, datetime.max.time())

    # 1. Effectifs & Présence Live (Widget 1)
    total_users = await User.find({"is_active": True, "role": {"$ne": "admin"}}).count()
    
    # Récupérer les émargements du jour
    today_attendances = await Attendance.find({
        "check_in": {"$gte": start_of_today, "$lte": end_of_today}
    }).to_list()
    
    present_user_ids = {att.user_id for att in today_attendances}
    nb_presents = len(present_user_ids)
    
    # Calcul du taux de présence en temps réel
    presence_rate = round((nb_presents / total_users * 100), 1) if total_users > 0 else 0

    # 2. Centre d'approbation Flash (Widget 2)
    # Récupère les 5 demandes les plus anciennes qui attendent une validation
    pending_leaves = await LeaveRequest.find({"status": "pending"}).sort("+created_at").limit(5).to_list()
    
    flash_requests = []
    for leave in pending_leaves:
        flash_requests.append({
            "id": str(leave.id),
            "fullname": leave.user_fullname,
            "type": leave.leave_type.capitalize(),
            "days": leave.number_of_days,
            "dates": f"Du {leave.start_date.strftime('%d/%m')} au {leave.end_date.strftime('%d/%m')}",
            "reason": leave.reason
        })

    # 3. Panneau des Alertes & Vigilance RH (Widget 3)
    alerts = []
    
    # Alerte A : Demandes en attente urgentes (plus de 3 jours sans réponse)
    three_days_ago = datetime.utcnow() - timedelta(days=3)
    old_pending = await LeaveRequest.find({"status": "pending", "created_at": {"$lt": three_days_ago}}).count()
    if old_pending > 0:
        alerts.append({
            "type": "danger",
            "message": f"{old_pending} demande(s) en attente depuis plus de 72 heures."
        })

    # Alerte B : Absences ou retards (Employés actifs non encore badgés aujourd'hui)
    # Note : À adapter selon les horaires de ton administration (ex: après 9h30)
    nb_absents_du_jour = total_users - nb_presents
    if nb_absents_du_jour > 0:
        alerts.append({
            "type": "warning",
            "message": f"{nb_absents_du_jour} employé(s) n'ont pas encore émargé aujourd'hui."
        })

    # Alerte C : Congés maladie sans justificatif téléversé
    missing_docs = await LeaveRequest.find({
        "leave_type": "sick",
        "medical_certificate_filename": None
    }).count()
    if missing_docs > 0:
        alerts.append({
            "type": "info",
            "message": f"{missing_docs} congé(s) maladie en attente de certificat médical."
        })

    return {
        "presence": {
            "total_employees": total_users,
            "present_count": nb_presents,
            "rate": presence_rate
        },
        "flash_requests": flash_requests,
        "alerts": alerts
    }

# Route pour traiter les actions flash (Approuver/Refuser) en tâche de fond (AJAX)
@router.post("/requests/flash-action/{action}/{request_id}")
async def flash_action(action: str, request_id: str, rh: User = Depends(get_rh_user)):
    if action not in ["approve", "reject"]:
        raise HTTPException(status_code=400, detail="Action invalide")
        
    leave = await LeaveRequest.get(request_id)
    if not leave:
        raise HTTPException(status_code=404, detail="Demande introuvable")
        
    leave.status = "approved" if action == "approve" else "rejected"
    leave.approved_by = f"{rh.prenom} {rh.nom}"
    leave.updated_at = datetime.utcnow()
    await leave.save()
    
    return {"status": "success", "message": f"Demande {leave.status}"}


@router.get("/requests", response_class=HTMLResponse)
async def list_all_requests(request: Request, rh: User = Depends(get_rh_user)):
    # Récupérer toutes les demandes triées par date de création décroissante
    requests_list = await LeaveRequest.find({}).sort("-created_at").to_list()
    
    # Récupérer la liste des services uniques pour le filtre
    users = await User.find({"is_active": True}).to_list()
    services = list(set(user.service for user in users if user.service))

    return templates.TemplateResponse("rh/requests.html", {
        "request": request,
        "rh": rh,
        "requests": requests_list,
        "services": services
    })

@router.get("/stats-page", response_class=HTMLResponse)
async def view_stats_page(request: Request, rh: User = Depends(get_rh_user)):
    # On récupère l'année en cours pour l'afficher par défaut dans les filtres
    current_year = date.today().year
    
    return templates.TemplateResponse("rh/stats.html", {
        "request": request,
        "rh": rh,
        "current_year": current_year
    })


from datetime import date, datetime, timedelta
from collections import defaultdict

@router.get("/stats-daily")
async def get_daily_attendance_stats(rh: User = Depends(get_rh_user)):
    today = date.today()
    
    # 1. Récupérer tous les employés actifs (hors admin)
    active_users = await User.find({"is_active": True, "role": {"$ne": "admin"}}).to_list()
    total_employees = len(active_users)
    
    if total_employees == 0:
        return {"by_service": {}, "weekly_trend": []}

    # Grouper les employés par service
    services_employees = defaultdict(list)
    for u in active_users:
        services_employees[u.service or "Sans service"].append(str(u.id))

    # 2. Analyser les présences d'AUJOURD'HUI
    start_of_today = datetime.combine(today, datetime.min.time())
    end_of_today = datetime.combine(today, datetime.max.time())
    
    today_attendances = await Attendance.find({
        "check_in": {"$gte": start_of_today, "$lte": end_of_today}
    }).to_list()
    
    present_ids = {str(att.user_id) for att in today_attendances}

    # Calculer les stats par service pour aujourd'hui
    stats_by_service = {}
    for service_name, user_ids in services_employees.items():
        nb_total = len(user_ids)
        nb_presents = sum(1 for uid in user_ids if uid in present_ids)
        nb_absents = nb_total - nb_presents
        
        # Taux d'absence = (absents / total) * 100
        absence_rate = round((nb_absents / nb_total) * 100, 1) if nb_total > 0 else 0.0
        
        stats_by_service[service_name] = {
            "total_agents": nb_total,
            "presents": nb_presents,
            "absents": nb_absents,
            "absence_rate": absence_rate
        }

    # 3. Évolution des absences sur les 7 derniers jours (Historique récent)
    weekly_trend = []
    # On parcourt les 7 derniers jours en arrière
    for i in range(6, -1, -1):
        target_date = today - timedelta(days=i)
        
        # Ignorer les week-ends (Samedi = 5, Dimanche = 6) si nécessaire
        if target_date.weekday() in [5, 6]:
            continue
            
        start_day = datetime.combine(target_date, datetime.min.time())
        end_day = datetime.combine(target_date, datetime.max.time())
        
        day_attendances = await Attendance.find({
            "check_in": {"$gte": start_day, "$lte": end_day}
        }).to_list()
        
        day_present_count = len({str(att.user_id) for att in day_attendances})
        day_absent_count = total_employees - day_present_count
        if day_absent_count < 0: day_absent_count = 0
        
        weekly_trend.append({
            "date": target_date.strftime("%d/%m"),
            "absents": day_absent_count,
            "presents": day_present_count
        })

    return {
        "by_service": stats_by_service,
        "weekly_trend": weekly_trend
    }


import base64
import os

@router.get("/requests/titre-conge/{request_id}")
async def generate_titre_conge(request_id: str, rh: User = Depends(get_rh_user)):
    # 1. Récupérer la demande de congé
    leave = await LeaveRequest.get(request_id)
    if not leave:
        raise HTTPException(status_code=404, detail="Demande introuvable")
        
    if leave.status != "approved":
        raise HTTPException(status_code=400, detail="Le titre de congé ne peut être généré que pour les demandes approuvées.")
        
    # 2. Récupérer l'utilisateur concerné
    user = await User.get(leave.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")

    buffer = io.BytesIO()
    # Marges standardisées de 2 cm
    doc = SimpleDocTemplate(
        buffer, 
        pagesize=A4, 
        rightMargin=2*cm, 
        leftMargin=2*cm, 
        topMargin=1.5*cm, 
        bottomMargin=1.5*cm
    )
    elements = []
    styles = getSampleStyleSheet()
    
    # Styles personnalisés
    title_style = ParagraphStyle(
        name="AdminTitle", 
        fontSize=18, 
        alignment=1, 
        fontName="Helvetica-Bold",
        spaceAfter=15,
        spaceBefore=10
    )
    header_left = ParagraphStyle(name="HLeft", fontSize=9, leading=12, alignment=0, fontName="Helvetica-Bold")
    header_right = ParagraphStyle(name="HRight", fontSize=9, leading=12, alignment=2, fontName="Helvetica-Bold")
    body_style = ParagraphStyle(name="AdminBody", fontSize=11, leading=16, spaceAfter=8)
    
    # --- EN-TÊTE ADMINISTRATIF AVEC LOGO ---
    # Remplacez le chemin par celui de votre logo réel dans votre projet
    logo_path = "app/static/images/logo_safi.png" 
    
    if os.path.exists(logo_path):
        from reportlab.platypus import Image
        logo_img = Image(logo_path, width=2.2*cm, height=2.2*cm)
    else:
        # Conteneur de substitution si l'image n'est pas encore sur le serveur
        logo_img = Paragraph("<font color='red'><b>LOGO<br/>CONSEIL SAFI</b></font>", header_left)

    header_table_data = [
        [
            Paragraph("ROYAUME DU MAROC<br/>MINISTÈRE DE L'INTÉRIEUR<br/>PROVINCE DE SAFI<br/>CONSEIL PROVINCIAL", header_left),
            logo_img,
            Paragraph(f"Safi, le : {date.today().strftime('%d/%m/%Y')}<br/>Service : {user.service.upper()}<br/>Réf : CR/{str(leave.id)[-6:].upper()}", header_right)
        ]
    ]
    
    header_table = Table(header_table_data, colWidths=[6.5*cm, 3*cm, 7.5*cm])
    header_table.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('ALIGN', (1,0), (1,0), 'CENTER'),
    ]))
    elements.append(header_table)
    
    # Séparateur horizontal
    elements.append(Spacer(1, 15))
    from reportlab.graphics.shapes import Drawing, Line
    d = Drawing(17*cm, 1)
    d.add(Line(0, 0, 17*cm, 0, strokeWidth=1, strokeColor=colors.gray))
    elements.append(d)
    elements.append(Spacer(1, 15))
    
    # --- TITRE DU DOCUMENT ---
    elements.append(Paragraph("TITRE DE CONGÉ", title_style))
    elements.append(Spacer(1, 10))
    
    # --- CORPS DU TEXTE ADMINISTRATIF ---
    intro_text = f"Le Président du Conseil Provincial de Safi atteste que :"
    elements.append(Paragraph(intro_text, body_style))
    elements.append(Spacer(1, 10))
    
    # --- TABLEAU DES CARACTÉRISTIQUES ---
    type_conge_labels = {
        "annual": "Congé Annuel",
        "sick": "Congé Maladie",
        "seniority": "Congé d'Ancienneté",
        "exceptional": "Congé Exceptionnel",
        "unpaid": "Congé Sans Solde",
        "maternity": "Congé de Maternité"
    }
    label_type = type_conge_labels.get(leave.leave_type, leave.leave_type.capitalize())

    details_data = [
        [Paragraph("<b>Nom & Prénom :</b>", body_style), Paragraph(f"{user.prenom} {user.nom}", body_style)],
        [Paragraph("<b>Rôle / Grade :</b>", body_style), Paragraph(leave.user_fullname if user.role == "agent" else user.role.replace('_', ' ').capitalize(), body_style)],
        [Paragraph("<b>Type de congé :</b>", body_style), Paragraph(f"<b>{label_type}</b>", body_style)],
        [Paragraph("<b>Période accordée :</b>", body_style), Paragraph(f"Du <b>{leave.start_date.strftime('%d/%m/%Y')}</b> au <b>{leave.end_date.strftime('%d/%m/%Y')}</b> inclus", body_style)],
        [Paragraph("<b>Durée totale :</b>", body_style), Paragraph(f"<b>{leave.number_of_days} Jour(s)</b>", body_style)],
    ]
    
    if leave.reason:
        details_data.append([Paragraph("<b>Motif / Justification :</b>", body_style), Paragraph(leave.reason, body_style)])

    details_table = Table(details_data, colWidths=[5*cm, 12*cm])
    details_table.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('BACKGROUND', (0,0), (0,-1), colors.whitesmoke),
        ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey),
        ('TOPPADDING', (0,0), (-1,-1), 8),
        ('BOTTOMPADDING', (0,0), (-1,-1), 8),
        ('LEFTPADDING', (0,0), (-1,-1), 10),
    ]))
    elements.append(details_table)
    elements.append(Spacer(1, 25))
    
    # --- MENTION DE REPRISE ---
    # Calcul théorique du jour de reprise (lendemain de la date de fin, +2j si c'est un vendredi pour tomber sur le lundi)
    reprise_date = leave.end_date + timedelta(days=1)
    if reprise_date.weekday() == 5: # Samedi
        reprise_date += timedelta(days=2)
    elif reprise_date.weekday() == 6: # Dimanche
        reprise_date += timedelta(days=1)
        
    reprise_text = f"L'intéressé(e) est tenu(e) de reprendre ses fonctions le : <b>{reprise_date.strftime('%d/%m/%Y')}</b> au sein de son service."
    elements.append(Paragraph(reprise_text, body_style))
    elements.append(Spacer(1, 35))
    
    # --- ZONE DE SIGNATURES ---
    sig_data = [
        [Paragraph("<u>Signature de l'Agent</u>", header_left), Paragraph("<u>Pour le Conseil Provincial</u><br/>Le Chef de Service RH", header_right)]
    ]
    sig_table = Table(sig_data, colWidths=[8.5*cm, 8.5*cm])
    sig_table.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 60), # Espace vide pour apposer le cachet
    ]))
    elements.append(sig_table)
    
    # Fonction de dessin pour encadrer joliment la page officielle
    def draw_page_border(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#1e3a8a")) # Bleu nuit institutionnel
        canvas.setLineWidth(2)
        # Dessine un cadre à 1cm du bord de la feuille
        canvas.rect(1*cm, 1*cm, A4[0] - 2*cm, A4[1] - 2*cm)
        canvas.restoreState()

    doc.build(elements, onFirstPage=draw_page_border)
    buffer.seek(0)
    
    filename = f"Titre_Conge_{user.nom}_{leave.start_date.strftime('%m_%Y')}.pdf"
    return StreamingResponse(
        buffer, 
        media_type="application/pdf", 
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

# ----------------------------------------------------------------------
# Statistiques détaillées (JSON pour graphiques)
# ----------------------------------------------------------------------
@router.get("/stats")
async def stats_data(
    rh: User = Depends(get_rh_user),
    year: Optional[int] = Query(default=None),
    service: Optional[str] = Query(default=None)
):
    if not year:
        year = date.today().year
    
    # 1. Récupérer les utilisateurs actifs
    users = await User.find({"is_active": True}).to_list()
    
    stats_by_service = {}
    
    # Initialiser les services existants pour éviter les clés manquantes
    for user in users:
        if user.service not in stats_by_service:
            stats_by_service[user.service] = {"total_days": 0, "nb_employees": 0, "absenteeism_rate": 0}
        stats_by_service[user.service]["nb_employees"] += 1

    # 2. Récupérer toutes les demandes approuvées pour l'année en une seule fois (Plus performant)
    start_year = date(year, 1, 1)
    end_year = date(year + 1, 1, 1)
    
    all_leaves = await LeaveRequest.find({
        "status": "approved",
        "start_date": {"$gte": start_year, "$lt": end_year}
    }).to_list()
    
    # Mapper les demandes aux services des utilisateurs
    user_service_map = {str(u.id): u.service for u in users}
    
    for leave in all_leaves:
        u_service = user_service_map.get(leave.user_id)
        if u_service in stats_by_service:
            stats_by_service[u_service]["total_days"] += leave.number_of_days

    # Calcul du taux d'absentéisme par service
    for serv, data in stats_by_service.items():
        if data["nb_employees"] > 0:
            # 22 jours ouvrés par mois * 12 mois = 264 jours par an
            total_workdays_year = data["nb_employees"] * 22 * 12 
            data["absenteeism_rate"] = (data["total_days"] / total_workdays_year) * 100
        else:
            data["absenteeism_rate"] = 0
    
    # 3. Évolution mensuelle (Correction du .sum() qui plantait)
    monthly_stats = []
    for month in range(1, 13):
        start_month = date(year, month, 1)
        if month == 12:
            end_month = date(year + 1, 1, 1)
        else:
            end_month = date(year, month + 1, 1)
            
        # On filtre manuellement ou via une liste pour éviter le crash de .sum()
        month_leaves = [
            l.number_of_days for l in all_leaves 
            if start_month <= leave.start_date < end_month
        ]
        days_approved = sum(month_leaves)
        
        monthly_stats.append({"month": month, "days": days_approved})
    
    return {
        "by_service": stats_by_service,
        "monthly": monthly_stats
    }

# ----------------------------------------------------------------------
# Page des statistiques (avec graphiques)
# ----------------------------------------------------------------------
@router.get("/statistiques", response_class=HTMLResponse)
async def rh_statistiques(request: Request, rh: User = Depends(get_rh_user)):
    return templates.TemplateResponse("rh/statistiques.html", {
        "request": request,
        "rh": rh,
        "current_year": date.today().year
    })

# ----------------------------------------------------------------------
# Relevés mensuels des absences (formulaire + génération)
# ----------------------------------------------------------------------
@router.get("/releves", response_class=HTMLResponse)
async def rh_releves_form(request: Request, rh: User = Depends(get_rh_user)):
    return templates.TemplateResponse("rh/releves.html", {
        "request": request,
        "rh": rh,
        "now": datetime.now(),
    })



@router.post("/releves/generate")
async def generate_releve(
    request: Request,
    rh: User = Depends(get_rh_user),
    month: int = Form(...),
    year: int = Form(...),
    format: str = Form(...),  # "pdf" ou "excel"
    service: Optional[str] = Form(None)
):
    # Récupérer les demandes approuvées dans la période
    start_date = date(year, month, 1)
    if month == 12:
        end_date = date(year+1, 1, 1)
    else:
        end_date = date(year, month+1, 1)
    
    filter_criteria = {
        "status": "approved",
        "start_date": {"$gte": start_date, "$lt": end_date}
    }
    if service and service != "all":
        # On doit filtrer par service via l'utilisateur associé
        users_in_service = await User.find({"service": service, "is_active": True}).to_list()
        user_ids = [str(u.id) for u in users_in_service]
        filter_criteria["user_id"] = {"$in": user_ids}
    
    leaves = await LeaveRequest.find(filter_criteria).to_list()
    # Enrichir avec les infos utilisateur
    data = []
    for leave in leaves:
        user = await User.get(leave.user_id)
        data.append({
            "employe": f"{user.prenom} {user.nom}" if user else leave.user_fullname,
            "service": user.service if user else "",
            "type": leave.leave_type,
            "dates": f"{leave.start_date} au {leave.end_date}",
            "jours": leave.number_of_days,
            "motif": leave.reason
        })
    
    if format == "pdf":
        return generate_pdf_releve(data, month, year, service)
    else:
        return generate_excel_releve(data, month, year, service)

# ----------------------------------------------------------------------
# Gestion des utilisateurs
# ----------------------------------------------------------------------
@router.get("/users", response_class=HTMLResponse)
async def list_users(request: Request, rh: User = Depends(get_rh_user)):
    users = await User.find({}).sort("service", "nom").to_list()
    return templates.TemplateResponse("rh/users.html", {
        "request": request,
        "rh": rh,
        "users": users
    })

@router.get("/users/create", response_class=HTMLResponse)
async def create_user_form(request: Request, rh: User = Depends(get_rh_user)):
    return templates.TemplateResponse("rh/user_form.html", {
        "request": request,
        "rh": rh,
        "user": None
    })

@router.post("/users/create")
async def create_user(
    request: Request,
    rh: User = Depends(get_rh_user),
    email: str = Form(...),
    nom: str = Form(...),
    prenom: str = Form(...),
    service: str = Form(...),
    role: str = Form(...),
    date_embauche: str = Form(...),
    is_active: bool = Form(True),
    password: str = Form(...)
):
    existing = await User.find_one(User.email == email)
    if existing:
        return templates.TemplateResponse("rh/user_form.html", {
            "request": request, "rh": rh, "user": None, "error": "Email déjà utilisé"
        })
    new_user = User(
        email=email,
        nom=nom,
        prenom=prenom,
        service=service,
        role=role,
        password_hash=User.hash_password(password),
        date_embauche=date.fromisoformat(date_embauche),
        is_active=is_active
    )
    await new_user.insert()
    return RedirectResponse(url="/rh/users", status_code=303)

@router.get("/users/edit/{user_id}", response_class=HTMLResponse)
async def edit_user_form(request: Request, user_id: str, rh: User = Depends(get_rh_user)):
    user = await User.get(user_id)
    if not user:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse("rh/user_form.html", {
        "request": request, "rh": rh, "user": user
    })

@router.post("/users/edit/{user_id}")
async def edit_user(
    request: Request,
    user_id: str,
    rh: User = Depends(get_rh_user),
    email: str = Form(...),
    nom: str = Form(...),
    prenom: str = Form(...),
    service: str = Form(...),
    role: str = Form(...),
    date_embauche: str = Form(...),
    is_active: bool = Form(True),
    password: Optional[str] = Form(None)
):
    user = await User.get(user_id)
    if not user:
        raise HTTPException(status_code=404)
    user.email = email
    user.nom = nom
    user.prenom = prenom
    user.service = service
    user.role = role
    user.date_embauche = date.fromisoformat(date_embauche)
    user.is_active = is_active
    if password and password.strip():
        user.password_hash = User.hash_password(password)
    await user.save()
    return RedirectResponse(url="/rh/users", status_code=303)

@router.post("/users/toggle/{user_id}")
async def toggle_user_active(user_id: str, rh: User = Depends(get_rh_user)):
    user = await User.get(user_id)
    if user:
        user.is_active = not user.is_active
        await user.save()
    return RedirectResponse(url="/rh/users", status_code=303)

# ----------------------------------------------------------------------
# Exports pour la paie (CSV/Excel)
# ----------------------------------------------------------------------
@router.get("/exports/paie", response_class=HTMLResponse)
async def export_paie_form(request: Request, rh: User = Depends(get_rh_user)):
    return templates.TemplateResponse("rh/export_paie.html", {
        "request": request,
        "rh": rh
    })

@router.post("/exports/paie/generate")
async def generate_paie_export(
    month: int = Form(...),
    year: int = Form(...),
    format: str = Form("excel"),
    rh: User = Depends(get_rh_user)
):
    start_date = date(year, month, 1)
    if month == 12:
        end_date = date(year+1, 1, 1)
    else:
        end_date = date(year, month+1, 1)
    
    # Toutes les demandes approuvées dans le mois
    leaves = await LeaveRequest.find({
        "status": "approved",
        "start_date": {"$gte": start_date, "$lt": end_date}
    }).to_list()
    
    # Regrouper par employé
    paie_data = []
    for leave in leaves:
        user = await User.get(leave.user_id)
        if not user:
            continue
        paie_data.append({
            "Matricule": str(user.id)[-6:],  # ou un champ matricule si vous en avez
            "Nom": user.nom,
            "Prenom": user.prenom,
            "Service": user.service,
            "Type congé": leave.leave_type,
            "Nb jours": leave.number_of_days,
            "Date début": leave.start_date.isoformat(),
            "Date fin": leave.end_date.isoformat()
        })
    
    if format == "csv":
        import csv
        output = io.StringIO()
        if paie_data:
            writer = csv.DictWriter(output, fieldnames=paie_data[0].keys())
            writer.writeheader()
            writer.writerows(paie_data)
        response = StreamingResponse(iter([output.getvalue().encode('utf-8-sig')]), media_type="text/csv")
        response.headers["Content-Disposition"] = f"attachment; filename=paie_{year}_{month}.csv"
        return response
    else:
        # Excel via xlsxwriter
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output)
        worksheet = workbook.add_worksheet("Paie")
        if paie_data:
            headers = list(paie_data[0].keys())
            for col, header in enumerate(headers):
                worksheet.write(0, col, header)
            for row, record in enumerate(paie_data, start=1):
                for col, key in enumerate(headers):
                    worksheet.write(row, col, record[key])
        workbook.close()
        output.seek(0)
        response = StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response.headers["Content-Disposition"] = f"attachment; filename=paie_{year}_{month}.xlsx"
        return response
    

# ----------------------------------------------------------------------
# Attendance report (Feuilles de présence)
# ----------------------------------------------------------------------
@router.get("/attendance", response_class=HTMLResponse)
async def attendance_report_page(
    request: Request,
    rh: User = Depends(get_rh_user),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    service: Optional[str] = Query(None)
):
    return templates.TemplateResponse("rh/attendance_report.html", {
        "request": request,
        "rh": rh,
        "start_date": start_date,
        "end_date": end_date,
        "selected_service": service
    })

@router.get("/attendance/data")
async def attendance_report_data(
    request: Request,
    rh: User = Depends(get_rh_user),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    service: Optional[str] = Query(None)
):
    # Build date filters
    filter_criteria = {}
    if start_date:
        start = datetime.fromisoformat(start_date)
        filter_criteria["check_in"] = {"$gte": start}
    if end_date:
        end = datetime.fromisoformat(end_date)
        # We need logs where check_in <= end_date (or check_out >= start? We'll use check_in)
        if "check_in" in filter_criteria:
            filter_criteria["check_in"]["$lte"] = end
        else:
            filter_criteria["check_in"] = {"$lte": end}

    logs = await Attendance.find(filter_criteria).sort("-check_in").to_list()

    # Enrich with user service and filter by service
    enriched = []
    for log in logs:
        user = await User.get(log.user_id)
        if not user:
            continue
        if service and user.service != service:
            continue
        enriched.append({
            "id": str(log.id),
            "user_fullname": log.user_fullname,
            "service": user.service,
            "check_in": log.check_in.isoformat(),
            "check_out": log.check_out.isoformat() if log.check_out else None,
            "duration_minutes": log.duration_minutes,
            "status": "Présent" if log.check_out else "En cours"
        })

    return enriched

@router.get("/attendance/export/excel")
async def export_attendance_excel(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    service: Optional[str] = Query(None),
    rh: User = Depends(get_rh_user)
):
    data = await get_attendance_data(start_date, end_date, service)
    output = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Feuille de présence"
    headers = ["Employé", "Service", "Check-in", "Check-out", "Durée (min)", "Statut"]
    ws.append(headers)
    for row in data:
        ws.append([
            row["user_fullname"],
            row["service"],
            row["check_in"],
            row["check_out"] or "",
            row["duration_minutes"] or "",
            row["status"]
        ])
    # Auto-fit columns
    for col in ws.columns:
        max_length = 0
        col_letter = col[0].column_letter
        for cell in col:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        ws.column_dimensions[col_letter].width = min(max_length + 2, 40)
    wb.save(output)
    output.seek(0)
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            headers={"Content-Disposition": f"attachment; filename=attendance_{datetime.now().strftime('%Y%m%d')}.xlsx"})

@router.get("/attendance/export/pdf")
async def export_attendance_pdf(
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    service: Optional[str] = Query(None),
    rh: User = Depends(get_rh_user)
):
    data = await get_attendance_data(start_date, end_date, service)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4))
    elements = []
    styles = getSampleStyleSheet()
    title = Paragraph(f"Feuille de présence – {datetime.now().strftime('%d/%m/%Y')}", styles["Title"])
    elements.append(title)
    elements.append(Spacer(1, 12))
    if service:
        elements.append(Paragraph(f"Service : {service}", styles["Normal"]))
    if start_date or end_date:
        period = f"Période : {start_date or 'début'} → {end_date or 'aujourd\'hui'}"
        elements.append(Paragraph(period, styles["Normal"]))
    elements.append(Spacer(1, 12))
    if not data:
        elements.append(Paragraph("Aucune donnée trouvée.", styles["Normal"]))
    else:
        table_data = [["Employé", "Service", "Check-in", "Check-out", "Durée (min)", "Statut"]]
        for row in data:
            table_data.append([
                row["user_fullname"],
                row["service"],
                row["check_in"],
                row["check_out"] or "",
                str(row["duration_minutes"] or ""),
                row["status"]
            ])
        table = Table(table_data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.grey),
            ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0,0), (-1,0), 12),
            ('GRID', (0,0), (-1,-1), 1, colors.black)
        ]))
        elements.append(table)
    doc.build(elements)
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="application/pdf",
                            headers={"Content-Disposition": f"attachment; filename=attendance_{datetime.now().strftime('%Y%m%d')}.pdf"})

async def get_attendance_data(start_date: Optional[str], end_date: Optional[str], service: Optional[str]):
    filter_criteria = {}
    if start_date:
        start = datetime.fromisoformat(start_date)
        filter_criteria["check_in"] = {"$gte": start}
    if end_date:
        end = datetime.fromisoformat(end_date)
        if "check_in" in filter_criteria:
            filter_criteria["check_in"]["$lte"] = end
        else:
            filter_criteria["check_in"] = {"$lte": end}
    logs = await Attendance.find(filter_criteria).sort("-check_in").to_list()
    enriched = []
    for log in logs:
        user = await User.get(log.user_id)
        if not user:
            continue
        if service and user.service != service:
            continue
        enriched.append({
            "user_fullname": log.user_fullname,
            "service": user.service,
            "check_in": log.check_in.strftime("%d/%m/%Y %H:%M"),
            "check_out": log.check_out.strftime("%d/%m/%Y %H:%M") if log.check_out else None,
            "duration_minutes": log.duration_minutes,
            "status": "Présent" if log.check_out else "En cours"
        })
    return enriched
@router.get("/attendance/data")
async def attendance_report_data(
    month: Optional[int] = Query(None),
    year: Optional[int] = Query(None),
    service: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    rh: User = Depends(get_rh_user)
):
    # Better filtering logic here...
    filter_criteria = {}
    
    if month and year:
        start = date(year, month, 1)
        if month == 12:
            end = date(year+1, 1, 1)
        else:
            end = date(year, month+1, 1)
        filter_criteria["check_in"] = {"$gte": start, "$lt": end}

    # ... rest of your logic
@router.get("/attendance/day-status")
async def day_attendance_status(
    date: str = Query(...),
    service: Optional[str] = Query(None),
    rh: User = Depends(get_rh_user)
):
    day_start = datetime.fromisoformat(date)
    day_end = day_start + timedelta(days=1)
    
    # Get all active employees (optionally filtered by service)
    user_filter = {"is_active": True}
    if service:
        user_filter["service"] = service
    users = await User.find(user_filter).to_list()
    
    # Get all check-ins for that day
    attendance_filter = {
        "user_id": {"$in": [str(u.id) for u in users]},
        "check_in": {"$gte": day_start, "$lt": day_end}
    }
    attendances = await Attendance.find(attendance_filter).to_list()
    att_map = {att.user_id: att for att in attendances}
    
    result = []
    for user in users:
        att = att_map.get(str(user.id))
        result.append({
            "user_fullname": f"{user.prenom} {user.nom}",
            "service": user.service,
            "check_in": att.check_in.strftime("%H:%M") if att else None,
            "check_out": att.check_out.strftime("%H:%M") if att and att.check_out else None,
            "duration_minutes": att.duration_minutes if att else None,
            "status": "Présent" if att else "Absent"
        })
    return result

# ----------------------------------------------------------------------
# Utilitaires PDF et Excel
# ----------------------------------------------------------------------
def generate_pdf_releve(data, month, year, service):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=2*cm, leftMargin=2*cm, topMargin=2*cm, bottomMargin=2*cm)
    elements = []
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(name="Title", fontSize=16, alignment=1, spaceAfter=20)
    title = Paragraph(f"Relevé des absences - {calendar.month_name[month]} {year}", title_style)
    elements.append(title)
    if service and service != "all":
        elements.append(Paragraph(f"Service : {service}", styles["Normal"]))
    elements.append(Spacer(1, 12))
    
    if not data:
        elements.append(Paragraph("Aucune absence enregistrée pour cette période.", styles["Normal"]))
    else:
        table_data = [["Employé", "Service", "Type", "Dates", "Jours", "Motif"]]
        for row in data:
            table_data.append([row["employe"], row["service"], row["type"], row["dates"], str(row["jours"]), row["motif"]])
        table = Table(table_data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.grey),
            ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,0), 10),
            ('BOTTOMPADDING', (0,0), (-1,0), 12),
            ('BACKGROUND', (0,1), (-1,-1), colors.beige),
            ('GRID', (0,0), (-1,-1), 1, colors.black)
        ]))
        elements.append(table)
    doc.build(elements)
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename=releve_{year}_{month}.pdf"})

def generate_excel_releve(data, month, year, service):
    wb = Workbook()
    ws = wb.active
    ws.title = f"Absences {month}-{year}"
    ws.append(["Employé", "Service", "Type", "Dates", "Jours", "Motif"])
    for row in data:
        ws.append([row["employe"], row["service"], row["type"], row["dates"], row["jours"], row["motif"]])
    # Mise en forme
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDDDDD")
    for col in ws.columns:
        max_length = 0
        col_letter = col[0].column_letter
        for cell in col:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        ws.column_dimensions[col_letter].width = min(max_length+2, 30)
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f"attachment; filename=releve_{year}_{month}.xlsx"})