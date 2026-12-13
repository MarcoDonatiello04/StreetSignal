
from pydantic import BaseModel, Field
from typing import Literal
from datetime import datetime


class ReportCreate(BaseModel):
    category: Literal[
        "ostacolo",
        "buca",
        "segnaletica"
    ]

    
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    description: str | None = None


class Report(ReportCreate):
    id: str
    created_at: datetime


class ReportResponse(BaseModel):
    message: str
    report: Report
