import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import Delete

from app.config.database import get_db
from app.config.settings import settings
from app.models.entities import (
    AnalystPermission, Eco, EcoHistory, FieldPermission, Manager, ObuAuMapping,
    OwnerGroupMapping, User,
)
from app.schemas.eco import EcoCreate, EcoUpdate
from app.schemas.eco_automation import EcoAutomationRequest
from app.services.eco_base_replacement_service import EcoBaseReplacementService
from app.services.eco_import_service import EcoImportService
from app.services.eco_service import EcoService
from app.utils.security import create_token
from main import app
from test_eco_bulk_delete_postgres import (
    PausingDeleteSession, _wait_for_relation_lock, _writer_operation, admin_for,
    eco_code, marker, postgres_engine, require_empty_integration_ecos, seed_eco,
)
from test_eco_import_service import create_workbook, edit_workbook


BASE_PATH = "/api/v1/ecos/base-replacement"


@pytest.fixture
def actor_id(postgres_engine, marker):
    email = admin_for(marker).email
    with Session(postgres_engine) as session:
        actor = User(email=email, full_name="Integration admin", role="admin", hashed_password="fixture")
        session.add(actor)
        session.commit()
        user_id = actor.id
    yield user_id
    with postgres_engine.begin() as connection:
        connection.execute(delete(Eco).where(Eco.eco == f"{eco_code(marker)}-writer".upper()))


@pytest.fixture
def api(postgres_engine, actor_id, monkeypatch):
    def isolated_session():
        with Session(postgres_engine) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, isolated_session)
    monkeypatch.setattr(settings, "enable_eco_base_replacement", True)
    client = TestClient(app)
    with Session(postgres_engine) as session:
        client.headers["Authorization"] = "Bearer " + create_token(session.get(User, actor_id))
    yield client
    client.close()


def workbook(marker, items=(10, 11), *, same_fields=False):
    return create_workbook(rows=[
        {
            "item": item, "product": "Integration fixture", "obu": "NW1",
            "item_type": "MEC", "eco_type": "REGULAR", "change_bom": "YES",
            "status": "RELEASED", "receb": "NORMAL", "eco": eco_code(marker) + "-writer",
            "change_reason": "Synthetic occurrence" if same_fields else f"Synthetic occurrence {index}",
            "hq_eco_release_date": date(2026, 1, 2), "az_eco_register_date": date(2026, 1, 5),
        }
        for index, item in enumerate(items)
    ])


def preview(api, content):
    return api.post(f"{BASE_PATH}/preview", files={"file": ("fixture.xlsx", content)})


def confirm(api, content, token, **fields):
    return api.post(f"{BASE_PATH}/confirm", files={"file": ("fixture.xlsx", content)}, data={
        "preview_token": token, "confirmation": "SUBSTITUIR", "backup_confirmed": "true", **fields,
    })


def test_requires_admin_and_enabled(api, marker, postgres_engine, actor_id, monkeypatch):
    content = workbook(marker)
    assert api.get(f"{BASE_PATH}/availability").json() == {"enabled": True}
    token = preview(api, content).json()["preview_token"]
    assert token
    monkeypatch.setattr(settings, "enable_eco_base_replacement", False)
    assert api.get(f"{BASE_PATH}/availability").json() == {"enabled": False}
    assert preview(api, content).status_code == 404
    assert confirm(api, content, token).status_code == 404
    monkeypatch.setattr(settings, "enable_eco_base_replacement", True)
    with Session(postgres_engine) as session:
        actor = session.get(User, actor_id)
        actor.role = "analyst"
        session.add(AnalystPermission(user_email=actor.email, can_bulk_edit=True))
        session.commit()
    assert api.get(f"{BASE_PATH}/availability").status_code == 403
    assert preview(api, content).status_code == 403
    assert confirm(api, content, token).status_code == 403
    del api.headers["Authorization"]
    assert preview(api, content).status_code in (401, 403)
    assert confirm(api, content, token).status_code in (401, 403)


def test_rejects_missing_incorrect_and_swapped_confirmations(api, marker):
    content = workbook(marker)
    token = preview(api, content).json()["preview_token"]
    assert confirm(api, content, token, confirmation=None).status_code == 422
    assert confirm(api, content, token, confirmation="EXCLUIR").status_code == 422
    assert confirm(api, content, token, backup_confirmed=None).status_code == 422
    assert confirm(api, content, token, backup_confirmed="false").status_code == 422
    assert confirm(api, workbook(marker, (20,)), token).status_code == 422


def test_rejects_invalid_empty_and_duplicates_and_checks_late_rows(api, marker, monkeypatch):
    for content in (b"", b"invalid", workbook(marker, ())):
        assert preview(api, content).status_code == 422
    duplicate_item = preview(api, workbook(marker, (10, 10))).json()
    assert duplicate_item["error_rows"] == 2
    assert duplicate_item["preview_token"] is None
    duplicate_fields = preview(api, workbook(marker, same_fields=True)).json()
    assert duplicate_fields["duplicate_rows"] == 1
    assert not duplicate_fields["can_replace"]

    monkeypatch.setattr(EcoImportService, "MAX_PREVIEW_ROWS", 1)
    late_error = preview(api, workbook(marker, (10, 11, -12))).json()
    assert late_error["new_rows"] == 2
    assert late_error["error_rows"] == 1
    assert late_error["preview_token"] is None


@pytest.mark.parametrize("existing", [False, True])
def test_replaces_with_formulas_and_preserves_related_data(api, marker, postgres_engine, actor_id, existing):
    content = edit_workbook(workbook(marker), lambda sheet: setattr(sheet["B9"], "value", "=B8+1"))
    email = admin_for(marker).email
    old_ids = []
    related = [
        AnalystPermission(user_email=email, can_bulk_edit=True),
        FieldPermission(user_email=email, field_key="title", can_edit=True),
        ObuAuMapping(obu=f"IT-{marker[-20:]}", au="IT"),
        OwnerGroupMapping(owner=f"{marker}@owner.invalid", group_name="IT"),
        Manager(name=f"Manager {marker}"),
    ]
    with Session(postgres_engine) as session:
        service = EcoService(session, session.get(User, actor_id))
        if existing:
            service.create(EcoCreate(eco=eco_code(marker), title="Manual fixture"))
            service.sync_automation(EcoAutomationRequest(eco=eco_code(marker) + "-writer", title="RPA fixture"))
            old_ids = list(session.scalars(select(Eco.id)))
        history_ids = list(session.scalars(select(EcoHistory.id).where(EcoHistory.user_email == email)))
        session.add_all(related)
        session.commit()
        related_ids = [(type(row), row.id) for row in related]

    result = preview(api, content).json()
    assert result["current_rows"] == len(old_ids)
    assert result["new_rows"] == 2
    second_token = preview(api, content).json()["preview_token"]
    response = confirm(api, content, result["preview_token"])
    assert response.status_code == 200, response.text
    assert response.json() == {"previous_rows": len(old_ids), "inserted_rows": 2}
    assert confirm(api, content, result["preview_token"]).status_code == 409
    assert confirm(api, content, second_token).status_code == 409

    with Session(postgres_engine) as session:
        rows = list(session.scalars(select(Eco).order_by(Eco.position)))
        assert [row.item for row in rows] == [10, 11]
        assert all(row.id not in old_ids for row in rows)
        assert session.get(User, actor_id)
        assert all(session.get(model, key) for model, key in related_ids)
        assert all(session.get(EcoHistory, key) for key in history_ids)
        audit = session.scalar(select(EcoHistory).where(
            EcoHistory.field_key == "base_replacement", EcoHistory.user_email == email
        ))
        assert (audit.old_value, audit.new_value, audit.user_name) == (str(len(old_ids)), "2", "Integration admin")
        assert audit.created_at
        session.execute(text("LOCK TABLE ecos IN ACCESS EXCLUSIVE MODE NOWAIT"))


@pytest.mark.parametrize("failure", ["after_delete", "insert"])
def test_rolls_back_and_releases_lock(api, marker, postgres_engine, actor_id, failure):
    old_id, _ = seed_eco(postgres_engine, marker)
    content = workbook(marker)
    token = preview(api, content).json()["preview_token"]

    class FaultSession(Session):
        def execute(self, statement, *args, **kwargs):
            result = super().execute(statement, *args, **kwargs)
            if failure == "after_delete" and isinstance(statement, Delete):
                raise RuntimeError("fixture failure after DELETE")
            return result

        def flush(self, objects=None):
            if failure == "insert":
                pending = [row for row in self.new if isinstance(row, Eco)]
                if len(pending) == 2:
                    pending[1].item = pending[0].item
            super().flush(objects)

    with FaultSession(postgres_engine) as session:
        service = EcoBaseReplacementService(session, session.get(User, actor_id))
        with pytest.raises(RuntimeError if failure == "after_delete" else IntegrityError):
            service.confirm(content, "fixture.xlsx", token, "SUBSTITUIR", True)
        with Session(postgres_engine) as observer:
            observer.execute(text("LOCK TABLE ecos IN ACCESS EXCLUSIVE MODE NOWAIT"))
            assert list(observer.scalars(select(Eco.id))) == [old_id]
            assert observer.scalar(select(EcoHistory).where(
                EcoHistory.user_email == admin_for(marker).email,
                EcoHistory.field_key == "base_replacement",
            )) is None

    assert confirm(api, content, token).status_code == 200


@pytest.mark.parametrize("mode", ["rpa_create", "excel_import", "manual_insert", "manual_update", "manual_delete"])
def test_serializes_live_writers_and_rejects_concurrent_confirmation(api, marker, postgres_engine, actor_id, mode):
    old_id, old_item = seed_eco(postgres_engine, marker)
    content = workbook(marker)
    token = preview(api, content).json()["preview_token"]
    delete_reached, release = threading.Event(), threading.Event()
    replacement_pid, writer_pid = [], []
    writer_started = threading.Event()

    class RecordingDeleteSession(PausingDeleteSession):
        def execute(self, statement, *args, **kwargs):
            if isinstance(statement, Delete):
                replacement_pid.append(self.scalar(text("SELECT pg_backend_pid()")))
            return super().execute(statement, *args, **kwargs)

    def replace():
        with RecordingDeleteSession(
            bind=postgres_engine, delete_reached=delete_reached, release_delete=release
        ) as session:
            service = EcoBaseReplacementService(session, session.get(User, actor_id))
            return service.confirm(content, "fixture.xlsx", token, "SUBSTITUIR", True)

    def write():
        with Session(postgres_engine) as session:
            writer_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
            writer_started.set()
            return _writer_operation(mode, session, marker, old_id, old_item)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replacement = pool.submit(replace)
        try:
            assert delete_reached.wait(8)
            assert confirm(api, content, token).status_code == 409
            writer = pool.submit(write)
            assert writer_started.wait(5)
            assert _wait_for_relation_lock(postgres_engine, writer_pid[0], blocker_pid=replacement_pid[0])
        finally:
            release.set()
        assert replacement.result(timeout=10) == {"previous_rows": 1, "inserted_rows": 2}
        if mode in {"manual_update", "manual_delete"}:
            with pytest.raises(HTTPException, match="404"):
                writer.result(timeout=10)
        else:
            assert writer.result(timeout=10)


def test_stale_preview_and_conventional_import_before_and_after(api, marker, postgres_engine, actor_id):
    first = workbook(marker, (20,))
    replacement = workbook(marker, (10, 11))
    after = workbook(marker, (30,))
    before_token = preview(api, replacement).json()["preview_token"]
    with Session(postgres_engine) as session:
        actor = session.get(User, actor_id)
        import_service = EcoImportService(session, actor)
        import_service.import_file(first, "before.xlsx")
    assert confirm(api, replacement, before_token).status_code == 409

    fresh = preview(api, replacement).json()["preview_token"]
    assert confirm(api, replacement, fresh).status_code == 200
    with Session(postgres_engine) as session:
        actor = session.get(User, actor_id)
        # Distinguish the new occurrence from those already in the replacement.
        after = edit_workbook(after, lambda sheet: setattr(sheet["O8"], "value", "After replacement"))
        EcoImportService(session, actor).import_file(after, "after.xlsx")
        assert set(session.scalars(select(Eco.item))) == {10, 11, 30}


def test_rechecks_mapping_and_row_versions(api, marker, postgres_engine, actor_id):
    row_id, _ = seed_eco(postgres_engine, marker, item=10)
    content = workbook(marker)
    token = preview(api, content).json()["preview_token"]
    with Session(postgres_engine) as session:
        EcoService(session, session.get(User, actor_id)).update(row_id, EcoUpdate(title="New revision"))
    assert confirm(api, content, token).status_code == 409

    token = preview(api, content).json()["preview_token"]
    with Session(postgres_engine) as session:
        session.add(ObuAuMapping(obu=f"IT-{marker[-20:]}", au="NEW"))
        session.commit()
    assert confirm(api, content, token).status_code == 409
