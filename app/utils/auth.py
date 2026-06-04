from fastapi import Request
from app.utils.security import decode_access_token
from app.models.user import User

async def get_current_user(request: Request) -> User | None:
    token = request.cookies.get("access_token")
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    user_id = payload.get("sub")
    if not user_id:
        return None
    user = await User.get(user_id)
    return user