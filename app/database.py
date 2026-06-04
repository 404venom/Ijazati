from motor.motor_asyncio import AsyncIOMotorClient
from beanie import init_beanie
from app.models.attendance import Attendance
from app.models.leave_request import LeaveRequest
from app.models.user import User
from app.config import settings

async def init_db():
    client = AsyncIOMotorClient(settings.MONGO_URI)
    database = client[settings.DB_NAME]
    await init_beanie(database, document_models=[User, LeaveRequest, Attendance])