from beanie import Document
from datetime import datetime
from typing import Optional

class Attendance(Document):
    user_id: str
    user_email: str
    user_fullname: str
    check_in: datetime
    check_out: Optional[datetime] = None
    duration_minutes: Optional[int] = None   # calculated after check-out
    created_at: datetime = datetime.utcnow()

    class Settings:
        name = "attendances"