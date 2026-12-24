from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class HelloResponse(BaseModel):
    message: str


class GreetingIn(BaseModel):
    name: str = Field(min_length=1, max_length=100, examples=["Ada"])


class GreetingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    created_at: datetime


class HealthResponse(BaseModel):
    status: str


class ReadyResponse(BaseModel):
    status: str
    database: str
