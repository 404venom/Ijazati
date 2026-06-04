# create_test_user.py
import asyncio
from app.database import init_db
from app.models.user import User
from datetime import datetime

async def create():
    await init_db()
    user = User(
        email="agent@maroc.ma",
        nom="Benali",
        prenom="Sanae",
        service="Informatique",
        role="agent",
        password_hash=User.hash_password("test123"),
        date_embauche=datetime(2020, 6, 1),
        annual_leave_remaining=18.5,
        sick_leave_remaining=25,
        seniority_leave_remaining=3,
        exceptional_leave_remaining=5
    )
    await user.insert()
    print("Employé créé")

asyncio.run(create())