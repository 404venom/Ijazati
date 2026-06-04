from beanie import Document
from pydantic import EmailStr, Field
from typing import List, Optional
from datetime import datetime
from passlib.context import CryptContext
from app.models.leave_request import LeaveRequest

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class User(Document):
    email: EmailStr = Field(unique=True, index=True)
    nom: str
    prenom: str
    service: str
    role: str  # "agent", "chef_service", "rh", "admin"
    password_hash: str
    date_embauche: datetime
    is_active: bool = True
    phone: Optional[str] = None
    address: Optional[str] = None
    avatar_filename: Optional[str] = None
    website: Optional[str] = None
    bio: Optional[str] = None
     # Soldes pour l'année en cours (on calculera dynamiquement plus tard)
    annual_leave_remaining: float = 22.0
    sick_leave_remaining: float = 30.0
    seniority_leave_remaining: float = 0.0
    exceptional_leave_remaining: float = 5.0
    # historique des demandes (embedded)
    leave_requests: List['LeaveRequest'] = []
    

    def verify_password(self, plain_password: str) -> bool:
        return pwd_context.verify(plain_password, self.password_hash)
    

    @classmethod
    def hash_password(cls, plain_password: str) -> str:
        return pwd_context.hash(plain_password)

    class Settings:
        name = "users"