from beanie import Document
from datetime import datetime
from typing import Optional

class ChatMessage(Document):
    user_id: str
    user_email: str
    role: str  # 'user' ou 'assistant'
    content: str
    created_at: datetime = datetime.utcnow()

    class Settings:
        name = "chat_messages"