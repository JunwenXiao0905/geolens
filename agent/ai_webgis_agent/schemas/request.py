from pydantic import BaseModel, Field


class RunCreateRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    uploaded_dataset_ids: list[str] = Field(default_factory=list, max_length=10)
    session_id: str | None = Field(default=None, max_length=100)


class ClarificationAnswerRequest(BaseModel):
    optionId: str = Field(min_length=1, max_length=100)