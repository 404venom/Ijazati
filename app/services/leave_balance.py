# app/services/leave_balance.py

from datetime import date
from typing import Dict
from app.models.user import User
from app.models.leave_request import LeaveRequest

# Règles métier (à déplacer dans une table paramètre plus tard)
LEAVE_QUOTAS = {
    "annual": 22.0,       # jours ouvrés
    "sick": 30.0,
    "seniority": 0.0,     # dépend de l'ancienneté, calcule à part
    "exceptional": 5.0,
    "unpaid": float("inf"),
    "maternity": float("inf"),
}

async def get_remaining_balances(user: User, reference_date: date = None) -> Dict[str, float]:
    """Retourne les soldes restants pour chaque type de congé."""
    if reference_date is None:
        reference_date = date.today()

    # 1. Plafonds de base
    quotas = LEAVE_QUOTAS.copy()
    # Ajustement pour l'ancienneté (ex: +1j par année)
    years_of_service = (reference_date - user.date_embauche).days // 365
    quotas["seniority"] = years_of_service  # ou un calcul plus précis

    # 2. Récupérer toutes les demandes approuvées pour cet utilisateur
    approved_requests = await LeaveRequest.find(
        LeaveRequest.user_id == user.id,
        LeaveRequest.status == "approved",
        LeaveRequest.start_date <= reference_date  # optionnel : ne compter que les congés déjà commencés ou à venir ?
    ).to_list()

    # 3. Agréger les jours pris par type
    used = {t: 0.0 for t in quotas.keys()}
    for req in approved_requests:
        if req.leave_type in used:
            used[req.leave_type] += req.number_of_days

    # 4. Calculer le reste
    remaining = {t: quotas[t] - used[t] for t in quotas}
    # Gérer l'infini pour les types illimités
    for t in ["unpaid", "maternity"]:
        remaining[t] = float("inf")
    return remaining