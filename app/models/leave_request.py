from beanie import Document
from pydantic import Field
from datetime import date, datetime
from typing import Optional

class LeaveRequest(Document):
    user_id: str = Field(..., index=True)
    user_email: str
    user_fullname: str
    leave_type: str  # annual, sick, seniority, exceptional, unpaid, maternity
    start_date: date
    end_date: date
    number_of_days: float
    reason: str
    remarks: Optional[str] = None
    
    # Nouveaux champs pour demi-journée
    half_day_start: bool = False   # Demi-journée au début (matin)
    half_day_end: bool = False     # Demi-journée à la fin (après-midi)
    
    # Pour congé maladie / maternité
    medical_certificate_filename: Optional[str] = None
    due_date: Optional[date] = None  # Date prévue d'accouchement
    
    # Pour congé exceptionnel
    event_type: Optional[str] = None  # mariage, deces, pelerinage, etc.
    
    # Pour congé sans solde
    unpaid_justification: Optional[str] = None
    
    attachment_filename: Optional[str] = None
    status: str = "pending"
    approved_by: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    class Settings:
        name = "leave_requests"