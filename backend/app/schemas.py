from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_REGIONS = {"Asia Pacific", "United States", "Europe"}

class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    region: str = "Asia Pacific"

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Project name cannot be empty")
        return value

    @field_validator("region")
    @classmethod
    def valid_region(cls, value: str) -> str:
        if value not in ALLOWED_REGIONS:
            raise ValueError("Unsupported region")
        return value

class ProjectUpdate(ProjectCreate):
    pass

class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    region: str
    created_at: datetime
    updated_at: datetime
