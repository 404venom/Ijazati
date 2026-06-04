from fastapi import APIRouter, Request, Depends, HTTPException, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from datetime import date, datetime, timedelta
from typing import Optional, List
from bson import ObjectId

from app.models.user import User
from app.models.leave_request import LeaveRequest
from app.utils.auth import get_current_user
from app.utils.workdays import get_workdays  # on va créer cette fonction utilitaire

router = APIRouter(prefix="/manager", tags=["manager"])
templates = Jinja2Templates(directory="app/templates")

async def get_current_manager(request: Request) -> User:
    """Vérifie que l'utilisateur connecté est un chef de service."""
    user = await get_current_user(request)
    if not user or user.role != "chef_service":
        raise HTTPException(status_code=403, detail="Accès réservé aux chefs de service")
    return user

# ----------------------------------------------------------------------
# Tableau de bord du service
# ----------------------------------------------------------------------
@router.get("/dashboard", response_class=HTMLResponse)
async def manager_dashboard(request: Request, manager: User = Depends(get_current_manager)):
    # Récupérer tous les agents du même service
    agents = await User.find({"service": manager.service, "role": "agent"}).to_list()
    
    # Compter les demandes en attente pour ce service
    agent_ids = [str(a.id) for a in agents]
    pending_requests_count = await LeaveRequest.find({
        "user_id": {"$in": agent_ids},
        "status": "pending"
    }).count()
    
    # Aujourd'hui, agents absents (demandes approuvées couvrant la date du jour)
    today = date.today()
    absents_today = []
    for agent in agents:
        # Chercher une demande approuvée qui contient aujourd'hui
        leave = await LeaveRequest.find_one({
            "user_id": str(agent.id),
            "status": "approved",
            "start_date": {"$lte": today},
            "end_date": {"$gte": today}
        })
        if leave:
            absents_today.append(agent)
    
    # Statistiques rapides
    stats = {
        "total_agents": len(agents),
        "pending_requests": pending_requests_count,
        "absents_today": len(absents_today)
    }
    
    # Dernières demandes (5 dernières, toutes)
    recent_requests = await LeaveRequest.find({
        "user_id": {"$in": agent_ids}
    }).sort(-LeaveRequest.created_at).limit(5).to_list()
    
    return templates.TemplateResponse("manager/dashboard.html", {
        "request": request,
        "manager": manager,
        "agents": agents,
        "stats": stats,
        "recent_requests": recent_requests,
        "absents_today": absents_today
    })

# ----------------------------------------------------------------------
# Demandes à valider (liste des demandes en attente du service)
# ----------------------------------------------------------------------
@router.get("/pending-requests", response_class=HTMLResponse)
async def pending_requests(
    request: Request,
    manager: User = Depends(get_current_manager),
    status_filter: Optional[str] = Query(None)
):
    # Récupérer les agents du service
    agents = await User.find({"service": manager.service, "role": "agent"}).to_list()
    agent_ids = [str(a.id) for a in agents]
    
    # Filtre par statut (par défaut "pending")
    filter_status = status_filter if status_filter in ["pending", "approved", "rejected"] else "pending"
    filter_criteria = {
        "user_id": {"$in": agent_ids},
        "status": filter_status
    }
    leave_requests = await LeaveRequest.find(filter_criteria).sort(-LeaveRequest.created_at).to_list()
    
    # Pour chaque demande, on ajoute le nom de l'agent (déjà dans user_fullname, mais on peut rafraîchir)
    # On peut aussi enrichir avec les soldes de l'agent.
    
    # Compter le nombre de demandes par statut pour les onglets
    pending_count = await LeaveRequest.find({"user_id": {"$in": agent_ids}, "status": "pending"}).count()
    approved_count = await LeaveRequest.find({"user_id": {"$in": agent_ids}, "status": "approved"}).count()
    rejected_count = await LeaveRequest.find({"user_id": {"$in": agent_ids}, "status": "rejected"}).count()
    
    return templates.TemplateResponse("manager/pending_requests.html", {
        "request": request,
        "manager": manager,
        "requests": leave_requests,
        "current_status": filter_status,
        "pending_count": pending_count,
        "approved_count": approved_count,
        "rejected_count": rejected_count
    })

# ----------------------------------------------------------------------
# Calendrier collectif du service
# ----------------------------------------------------------------------
@router.get("/calendar", response_class=HTMLResponse)
async def team_calendar(
    request: Request,
    manager: User = Depends(get_current_manager),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None)
):
    # Déterminer le mois et l'année affichés
    today = date.today()
    display_year = year or today.year
    display_month = month or today.month
    
    # Récupérer les agents du service
    agents = await User.find({"service": manager.service, "role": "agent"}).to_list()
    agent_ids = [str(a.id) for a in agents]
    
    # Récupérer toutes les demandes approuvées pour ces agents, pour tout l'historique (ou sur une plage)
    # On se limite à l'année courante +-1 pour performance
    start_range = date(display_year, display_month, 1)
    # Calcul du dernier jour du mois
    if display_month == 12:
        end_range = date(display_year + 1, 1, 1) - timedelta(days=1)
    else:
        end_range = date(display_year, display_month + 1, 1) - timedelta(days=1)
    
    leaves = await LeaveRequest.find({
        "user_id": {"$in": agent_ids},
        "status": "approved",
        "start_date": {"$lte": end_range},
        "end_date": {"$gte": start_range}
    }).to_list()
    
    # Transformer en événements pour FullCalendar
    events = []
    for leave in leaves:
        # Trouver l'agent pour avoir son nom
        agent = next((a for a in agents if str(a.id) == leave.user_id), None)
        agent_name = agent.full_name if agent else leave.user_fullname
        events.append({
            "title": f"{agent_name} - {leave.leave_type}",
            "start": leave.start_date.isoformat(),
            "end": leave.end_date.isoformat(),
            "color": get_color_for_leave_type(leave.leave_type),
            "textColor": "#ffffff",
            "extendedProps": {
                "leave_id": str(leave.id),
                "status": leave.status
            }
        })
    
    return templates.TemplateResponse("manager/calendar.html", {
        "request": request,
        "manager": manager,
        "events": events,
        "year": display_year,
        "month": display_month,
        "agents": agents
    })

def get_color_for_leave_type(leave_type: str) -> str:
    colors = {
        "annual": "#3b82f6",   # bleu
        "sick": "#ef4444",     # rouge
        "seniority": "#10b981", # vert
        "exceptional": "#f59e0b", # orange
        "unpaid": "#6b7280",    # gris
        "maternity": "#ec4899"   # rose
    }
    return colors.get(leave_type, "#8b5cf6")

# ----------------------------------------------------------------------
# Détail d'une demande (pour approuver/refuser/modifier + commentaire)
# ----------------------------------------------------------------------
@router.get("/request/{request_id}", response_class=HTMLResponse)
async def view_request_detail(request: Request, request_id: str, manager: User = Depends(get_current_manager)):
    # Récupérer la demande
    leave_req = await LeaveRequest.get(request_id)
    if not leave_req:
        raise HTTPException(status_code=404, detail="Demande introuvable")
    
    # Vérifier que l'agent appartient bien au service du manager
    agent = await User.get(leave_req.user_id)
    if not agent or agent.service != manager.service:
        raise HTTPException(status_code=403, detail="Vous n'avez pas accès à cette demande")
    
    return templates.TemplateResponse("manager/request_detail.html", {
        "request": request,
        "manager": manager,
        "leave": leave_req,
        "agent": agent
    })

@router.post("/request/{request_id}/approve")
async def approve_request(
    request_id: str,
    request: Request,
    manager: User = Depends(get_current_manager),
    comment: str = Form("")
):
    leave_req = await LeaveRequest.get(request_id)
    if not leave_req:
        raise HTTPException(status_code=404, detail="Demande introuvable")
    agent = await User.get(leave_req.user_id)
    if not agent or agent.service != manager.service:
        raise HTTPException(status_code=403, detail="Accès non autorisé")
    
    if leave_req.status != "pending":
        return HTMLResponse("<div class='text-red-600'>Cette demande a déjà été traitée</div>", status_code=400)
    
    # Approuver
    leave_req.status = "approved"
    leave_req.approved_by = str(manager.id)
    # Optionnel : sauvegarder le commentaire dans un champ comment (à ajouter dans le modèle)
    # Si vous avez un champ `approval_comment`, vous pouvez le renseigner.
    await leave_req.save()
    
    # Déduire les jours consommés du solde de l'agent
    if leave_req.leave_type == "annual":
        agent.annual_leave_remaining -= leave_req.number_of_days
    elif leave_req.leave_type == "sick":
        agent.sick_leave_remaining -= leave_req.number_of_days
    elif leave_req.leave_type == "seniority":
        agent.seniority_leave_remaining -= leave_req.number_of_days
    elif leave_req.leave_type == "exceptional":
        agent.exceptional_leave_remaining -= leave_req.number_of_days
    await agent.save()
    
    # Redirection ou réponse HTMX
    if request.headers.get("HX-Request"):
        return HTMLResponse("<div class='text-green-600'>Demande approuvée avec succès</div>")
    return RedirectResponse(url="/manager/pending-requests", status_code=303)

@router.post("/request/{request_id}/reject")
async def reject_request(
    request_id: str,
    request: Request,
    manager: User = Depends(get_current_manager),
    comment: str = Form("")
):
    leave_req = await LeaveRequest.get(request_id)
    if not leave_req:
        raise HTTPException(status_code=404, detail="Demande introuvable")
    agent = await User.get(leave_req.user_id)
    if not agent or agent.service != manager.service:
        raise HTTPException(status_code=403, detail="Accès non autorisé")
    
    if leave_req.status != "pending":
        return HTMLResponse("<div class='text-red-600'>Cette demande a déjà été traitée</div>", status_code=400)
    
    leave_req.status = "rejected"
    leave_req.approved_by = str(manager.id)
    # Sauvegarder éventuellement le commentaire de rejet
    await leave_req.save()
    
    if request.headers.get("HX-Request"):
        return HTMLResponse("<div class='text-red-600'>Demande refusée</div>")
    return RedirectResponse(url="/manager/pending-requests", status_code=303)

# Route pour modifier une demande (si besoin)
@router.post("/request/{request_id}/modify")
async def modify_request(
    request_id: str,
    request: Request,
    manager: User = Depends(get_current_manager),
    start_date: str = Form(...),
    end_date: str = Form(...),
    reason: str = Form(...),
    comment: str = Form("")
):
    leave_req = await LeaveRequest.get(request_id)
    if not leave_req or leave_req.status != "pending":
        return HTMLResponse("<div class='text-red-600'>Impossible de modifier cette demande</div>", status_code=400)
    agent = await User.get(leave_req.user_id)
    if not agent or agent.service != manager.service:
        return HTMLResponse("<div class='text-red-600'>Accès non autorisé</div>", status_code=403)
    
    # Mettre à jour
    new_start = date.fromisoformat(start_date)
    new_end = date.fromisoformat(end_date)
    workdays = get_workdays(new_start, new_end)
    leave_req.start_date = new_start
    leave_req.end_date = new_end
    leave_req.number_of_days = workdays
    leave_req.reason = reason
    # On pourrait ajouter un champ modification_comment
    await leave_req.save()
    
    return RedirectResponse(url=f"/manager/request/{request_id}", status_code=303)