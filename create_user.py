import asyncio
from app.database import init_db
from app.models.user import User
from datetime import datetime

async def create_admin():
    await init_db()
    admin = User(
        email="admin@example.com",
        nom="Admin",
        prenom="Système",
        service="RH",
        role="admin",
        password_hash=User.hash_password("admin123"),
        date_embauche=datetime(2020, 1, 1),
        is_active=True
    )
    await admin.insert()
    print("Admin créé")

asyncio.run(create_admin())