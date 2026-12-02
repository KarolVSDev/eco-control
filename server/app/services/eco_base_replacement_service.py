import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from jose import JWTError, jwt
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError

from app.config.settings import settings
from app.models.entities import Eco, EcoHistory, User
from app.services.eco_import_service import EcoImportService


class EcoBaseReplacementService:
    TOKEN_AUDIENCE = "eco-base-replacement"

    def __init__(self, db, user):
        self.db = db
        self.user = user
        self.reader = EcoImportService(db, user)

    def _base_snapshot(self):
        # Include row versions so edits with an unchanged count invalidate the preview.
        count, revision = self.db.execute(text("""
            SELECT count(*), md5(coalesce(string_agg(
                id::text || ':' || xmin::text, ',' ORDER BY id
            ), ''))
            FROM ecos
        """)).one()
        return count, revision

    @staticmethod
    def _maps_revision(maps):
        return hashlib.sha256(json.dumps(maps, sort_keys=True).encode()).hexdigest()

    def _analyze(self, content, filename, maps):
        return self.reader.preview(
            content, filename, _include_all_rows=True, new_base=True, settings_maps=maps
        )

    @staticmethod
    def _can_replace(analysis):
        return analysis["can_import"] and analysis["duplicate_rows"] == 0

    def preview(self, content, filename, page):
        maps = self.reader._settings_maps()
        analysis = self._analyze(content, filename, maps)
        count, revision = self._base_snapshot()
        can_replace = self._can_replace(analysis)
        token = None
        if can_replace:
            token = jwt.encode({
                "aud": self.TOKEN_AUDIENCE,
                "sub": str(self.user.id),
                "jti": str(uuid4()),
                "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
                "file": hashlib.sha256(content).hexdigest(),
                "base": revision,
                "maps": self._maps_revision(maps),
            }, settings.jwt_secret, algorithm="HS256")

        issues = [
            {
                "excel_row": row["excel_row"],
                "errors": row["errors"] + (
                    ["Registro duplicado na planilha."] if row["action"] == "DUPLICATE" else []
                ),
                "warnings": row["warnings"],
            }
            for row in analysis["rows"]
            if row["errors"] or row["warnings"] or row["action"] == "DUPLICATE"
        ]
        limit = analysis["preview_limit"]
        return {
            "current_rows": count,
            "new_rows": analysis["new_rows"],
            "error_rows": analysis["error_rows"] + analysis["conflict_rows"],
            "duplicate_rows": analysis["duplicate_rows"],
            "warning_rows": analysis["warning_rows"],
            "can_replace": can_replace,
            "preview_token": token,
            "issue_pages": (len(issues) + limit - 1) // limit,
            "issues": issues[(page - 1) * limit:page * limit],
        }

    def confirm(self, content, filename, token, confirmation, backup_confirmed):
        if confirmation != "SUBSTITUIR" or not backup_confirmed:
            raise HTTPException(422, "Digite SUBSTITUIR e confirme a realização do backup.")

        try:
            claims = jwt.decode(
                token, settings.jwt_secret, algorithms=["HS256"],
                audience=self.TOKEN_AUDIENCE,
                options={"require_exp": True, "require_aud": True, "require_jti": True},
            )
            operation_id = UUID(claims["jti"])
        except (JWTError, ValueError):
            raise HTTPException(422, "Prévia inválida ou expirada. Gere uma nova prévia.") from None

        actor_id = self.user.id
        if (claims.get("sub") != str(actor_id)
                or claims.get("file") != hashlib.sha256(content).hexdigest()):
            raise HTTPException(422, "A confirmação deve usar a planilha e o administrador da prévia.")

        maps = self.reader._settings_maps()
        analysis = self._analyze(content, filename, maps)
        if not self._can_replace(analysis):
            raise HTTPException(422, "A planilha contém erros ou duplicidades, ou não possui ECOs válidas.")

        # End the read-only validation transaction. The write snapshot must see
        # transactions that committed before we acquired the exclusive lock.
        self.db.rollback()
        try:
            self.db.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
            self.db.execute(text("LOCK TABLE ecos IN ACCESS EXCLUSIVE MODE NOWAIT"))
            self.db.execute(text("LOCK TABLE obu_au_mappings, owner_group_mappings IN SHARE MODE NOWAIT"))

            actor = self.db.scalar(
                select(User).where(User.id == actor_id)
                .with_for_update(read=True, nowait=True)
                .execution_options(populate_existing=True)
            )
            if actor is None or not actor.active or actor.role != "admin":
                raise HTTPException(403, "Acesso restrito a administrador ativo.")

            if self.db.get(EcoHistory, operation_id):
                raise HTTPException(409, "Esta prévia já foi confirmada.")

            previous_count, revision = self._base_snapshot()
            if (claims.get("base") != revision
                    or claims.get("maps") != self._maps_revision(maps)
                    or maps != self.reader._settings_maps()):
                raise HTTPException(409, "A base ou os mapeamentos mudaram. Gere uma nova prévia.")

            # The deployed schema must preserve old UUIDs in history without a foreign key.
            if self.db.scalar(text("""
                SELECT EXISTS (
                    SELECT FROM pg_constraint WHERE contype = 'f' AND confrelid = 'ecos'::regclass
                )
            """)):
                raise HTTPException(409, "Existem referências à tabela de ECOs. Substituição bloqueada.")

            self.db.execute(delete(Eco).execution_options(synchronize_session=False))
            for position, row in enumerate(analysis["rows"], start=1):
                derived = row["derived"]
                self.db.add(Eco(
                    **row["data"], item=row["source_item"], position=position,
                    au=derived.get("au"), group_name=derived.get("group"), month=derived.get("month"),
                ))
            inserted_count = analysis["new_rows"]
            self.db.add(EcoHistory(
                id=operation_id, field_key="base_replacement",
                field_label="SUBSTITUIÇÃO DA BASE DE ECOS",
                old_value=str(previous_count), new_value=str(inserted_count),
                user_email=actor.email, user_name=actor.full_name, action="updated",
                created_at=func.clock_timestamp(),
            ))
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == "55P03":
                raise HTTPException(409, "A base está em uso. Aguarde e tente novamente.") from exc
            raise

        return {"previous_rows": previous_count, "inserted_rows": inserted_count}
