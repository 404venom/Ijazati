# create_manager.py
from app.database import init_db
from app.models.user import User
from datetime import datetime
import asyncio

async def create():
    await init_db()
    manager = User(
        email="chef@maroc.ma",
        nom="El Fassi",
        prenom="Karim",
        service="Informatique",
        role="chef_service",
        password_hash=User.hash_password("chef123"),
        date_embauche=datetime(2015, 1, 1),
        is_active=True
    )
    await manager.insert()
    print("Chef de service créé")

asyncio.run(create())