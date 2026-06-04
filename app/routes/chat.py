from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional
import httpx
import json

from app.utils.auth import get_current_user
from app.models.user import User

router = APIRouter(prefix="/chat", tags=["chat"])

class ChatRequest(BaseModel):
    message: str

# URL de l'API Ollama (locale)
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
MODEL_NAME = "llama3.2:3b"  

# Contexte système (prompt de base)
SYSTEM_PROMPT = """Tu es un assistant virtuel pour la gestion des congés dans une administration publique marocaine.
Tu connais le Statut Général de la Fonction Publique (Dahir n° 1-58-008).
Règles principales :
- Congés annuels : 22 jours ouvrables par an.
- Congés maladie : 30 jours par an (courte durée).
- Congés d'ancienneté : majoration selon années de service.
- Congés exceptionnels : 5 jours par an.
- Les demandes doivent être validées par le chef de service.
- Les vendredis et samedis ne sont pas comptés comme jours ouvrables (sauf exceptions).
- Pour connaître ton solde, l'utilisateur doit se connecter et consulter son espace.
- Tu ne dois pas inventer des informations personnelles (soldes individuels) mais tu peux expliquer les règles.
Réponds de manière claire, professionnelle, en français ou en arabe selon la langue de l'utilisateur.
Si la question n'est pas liée aux congés, réponds poliment que tu ne peux aider que sur ce sujet."""

@router.post("/ask")
async def chat_ask(
    request: Request,
    chat_req: ChatRequest,
    user: User = Depends(get_current_user)  # authentification requise
):
    """Endpoint qui interroge le modèle Ollama et retourne la réponse."""
    # Construction du message avec contexte utilisateur (optionnel)
    user_context = f"L'utilisateur est {user.prenom} {user.nom}, service {user.service}, rôle {user.role}. "
    
    # On ajoute les soldes si l'utilisateur le demande explicitement ? Mieux vaut ne pas les envoyer automatiquement.
    # On peut toutefois donner des infos générales.
    
    prompt = f"""{SYSTEM_PROMPT}

{user_context}
Question de l'utilisateur : {chat_req.message}
Réponse :"""

    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(
                OLLAMA_URL,
                json={
                    "model": MODEL_NAME,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.7, "max_tokens": 300}
                },
                timeout=None
            )
            response.raise_for_status()
            data = response.json()
            answer = data.get("response", "Désolé, je n'ai pas pu générer une réponse.")
        except Exception as e:
            answer = f"❌ Erreur de connexion au modèle IA. Vérifiez qu'Ollama est lancé. Détail : {str(e)}"

    # Optionnel : sauvegarder les messages dans MongoDB
    # await ChatMessage(user_id=str(user.id), user_email=user.email, role="user", content=chat_req.message).insert()
    # await ChatMessage(user_id=str(user.id), user_email=user.email, role="assistant", content=answer).insert()

    return JSONResponse({"response": answer})