from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.config.database import get_db
from app.config.settings import settings
from app.schemas.eco_base_replacement import (
    EcoReplacementAvailability, EcoReplacementPreview, EcoReplacementResult,
)
from app.services.eco_base_replacement_service import EcoBaseReplacementService
from app.utils.security import admin_user


router = APIRouter(prefix="/ecos/base-replacement", tags=["Substituição da base de ECOs"])
MAX_UPLOAD_BYTES = 500 * 1024 * 1024


def require_feature():
    if not settings.enable_eco_base_replacement:
        raise HTTPException(404, "Substituição da base indisponível.")


def read_workbook(file):
    filename = file.filename or ""
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(422, "Envie um arquivo .xlsx.")
    try:
        content = file.file.read(MAX_UPLOAD_BYTES + 1)
    except OSError as exc:
        raise HTTPException(422, "Não foi possível ler o arquivo enviado.") from exc
    if not content:
        raise HTTPException(422, "O arquivo enviado está vazio.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "O arquivo excede o limite de 500 MB.")
    return content, filename


@router.get("/availability", response_model=EcoReplacementAvailability)
def availability(user=Depends(admin_user)):
    return {"enabled": settings.enable_eco_base_replacement}


@router.post("/preview", response_model=EcoReplacementPreview, dependencies=[Depends(require_feature)])
def preview(
    file: UploadFile = File(...),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user=Depends(admin_user),
):
    return EcoBaseReplacementService(db, user).preview(*read_workbook(file), page)


@router.post("/confirm", response_model=EcoReplacementResult, dependencies=[Depends(require_feature)])
def confirm(
    file: UploadFile = File(...),
    preview_token: str = Form(...),
    confirmation: str = Form(...),
    backup_confirmed: bool = Form(...),
    db: Session = Depends(get_db),
    user=Depends(admin_user),
):
    return EcoBaseReplacementService(db, user).confirm(
        *read_workbook(file), preview_token, confirmation, backup_confirmed
    )
