from pydantic import BaseModel, EmailStr, Field
class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    workspace_name: str = Field(min_length=2, max_length=255)
class SignupResponse(BaseModel):
    user_id: int
    email: EmailStr
    workspace_id: int
    workspace_name: str
    workspace_slug: str
    role: str
class LoginRequest(BaseModel):
    email: EmailStr
    password: str
class LoginResponse(BaseModel):
    access_token: str
    token_type: str
class MeResponse(BaseModel):
    user_id: int
    email: EmailStr
    workspace_id: int
    workspace_name: str
    role: str
