from datetime import datetime
import asyncio
from app.database import init_db
from app.models.user import User

async def create_rh_user():
    await init_db()
    
    rh_user = User(
        email="rh@maroc.ma",
        nom="Benjelloun",
        prenom="Fatima",
        service="Ressources Humaines",
        role="rh",   # ← rôle RH
        password_hash=User.hash_password("rh123"),
        date_embauche=datetime(2010, 1, 1),
        is_active=True,
        annual_leave_remaining=22,
        sick_leave_remaining=30,
        seniority_leave_remaining=5,
        exceptional_leave_remaining=5
    )
    await rh_user.insert()
    print("✅ Utilisateur RH créé avec succès !")
    print(f"   Email : {rh_user.email}")
    print(f"   Mot de passe : rh123")
    print(f"   Rôle : {rh_user.role}")

if __name__ == "__main__":
    asyncio.run(create_rh_user())