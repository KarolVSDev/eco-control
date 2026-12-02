from pydantic import BaseModel


class EcoReplacementAvailability(BaseModel):
    enabled: bool


class EcoReplacementIssue(BaseModel):
    excel_row: int
    errors: list[str]
    warnings: list[str]


class EcoReplacementPreview(BaseModel):
    current_rows: int
    new_rows: int
    error_rows: int
    duplicate_rows: int
    warning_rows: int
    can_replace: bool
    preview_token: str | None
    issue_pages: int
    issues: list[EcoReplacementIssue]


class EcoReplacementResult(BaseModel):
    previous_rows: int
    inserted_rows: int
