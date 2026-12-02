from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class EcoImportExistingRecord(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    item: int | None = None
    eco: str | None = None
    obu: str | None = None
    product: str | None = None
    owner: str | None = None
    status: str | None = None


class EcoImportPreviewRow(BaseModel):
    model_config = ConfigDict(extra="allow")

    excel_row: int
    source_item: int | None = None
    eco: str | None = None
    action: Literal["NEW", "UPDATE", "DUPLICATE", "ERROR", "CONFLICT"]
    data: dict[str, Any]
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    existing: EcoImportExistingRecord | None = None
    duplicate_source: str | None = None


class EcoImportPreviewResponse(BaseModel):
    """Contract for the classified and optionally paginated XLSX preview."""

    model_config = ConfigDict(extra="allow")

    file_name: str
    sheet: str
    header_row: int
    total_rows: int
    valid_rows: int
    new_rows: int
    update_rows: int
    conflict_rows: int
    duplicate_rows: int
    error_rows: int
    warning_rows: int
    can_import: bool
    preview_limit: int
    preview_mode: str
    preview_filter: str
    preview_page: int
    preview_pages_total: int
    preview_has_more: bool
    preview_rows_total: int
    preview_rows_count: int
    preview_truncated: bool
    rows: list[EcoImportPreviewRow]
