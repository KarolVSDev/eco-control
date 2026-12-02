import threading
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config.database import get_db
from app.models.base import Base
from app.models.entities import (
    AnalystPermission,
    Eco,
    EcoHistory,
    FieldPermission,
    Manager,
    ObuAuMapping,
    OwnerGroupMapping,
    User,
)
from app.services.eco_service import EcoService
from app.utils.security import current_user
from main import app


DELETE_ALL_PATH = "/api/v1/ecos/bulk/all"
ADMIN = SimpleNamespace(
    role="admin",
    email="admin@example.com",
    full_name="Admin Test",
)


@pytest.fixture
def isolated_context():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    state = SimpleNamespace(user=ADMIN)
    overrides_before = app.dependency_overrides.copy()

    def override_db():
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[current_user] = lambda: state.user
    try:
        yield TestClient(app), state, session_factory, engine
    finally:
        app.dependency_overrides = overrides_before
        engine.dispose()


def seed_related_data(session_factory):
    with session_factory() as db:
        user = User(
            email="preserved@example.com",
            full_name="Preserved User",
            hashed_password="hash",
            role="analyst",
            active=True,
        )
        eco = Eco(
            eco="ECO-TO-CLEAR",
            item=1,
            position=1,
            obu="NW1",
        )
        db.add_all([
            user,
            eco,
            AnalystPermission(
                user_email=user.email,
                can_create_eco=True,
                can_bulk_edit=False,
                can_view_history=True,
            ),
            FieldPermission(
                user_email=user.email,
                field_key="title",
                can_view=True,
                can_edit=False,
            ),
            ObuAuMapping(obu="NW1", au="GLZ"),
            OwnerGroupMapping(owner="owner.test", group_name="BOM"),
            Manager(name="Manager Test"),
        ])
        db.flush()
        old_eco_id = eco.id
        db.add(
            EcoHistory(
                eco_id=eco.id,
                eco_code=eco.eco,
                item=eco.item,
                field_key="title",
                field_label="TITLE",
                old_value="Old",
                new_value="Current",
                user_email=user.email,
                user_name=user.full_name,
                action="updated",
            )
        )
        db.commit()
    return old_eco_id


def test_admin_can_clear_ecos_and_preserves_other_data_and_history(
    isolated_context,
):
    client, _, session_factory, engine = isolated_context
    old_eco_id = seed_related_data(session_factory)
    delete_statements = []

    def record_delete(_conn, _cursor, statement, _params, _ctx, _many):
        if statement.lstrip().upper().startswith("DELETE FROM ECOS"):
            delete_statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_delete)
    try:
        response = client.request(
            "DELETE",
            DELETE_ALL_PATH,
            json={"confirmation": "EXCLUIR"},
        )
    finally:
        event.remove(engine, "before_cursor_execute", record_delete)

    assert response.status_code == 200
    assert response.json() == {"deleted_rows": 1}
    assert len(delete_statements) == 1

    history_response = client.get(
        "/api/v1/history",
        params={"action": "deleted"},
    )
    assert history_response.status_code == 200
    bulk_event = next(
        row
        for row in history_response.json()["items"]
        if row["field_key"] == "bulk_delete_all"
    )
    assert bulk_event["action"] == "deleted"
    assert bulk_event["old_value"] == "1"

    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Eco)) == 0
        assert db.scalar(select(func.count()).select_from(User)) == 1
        assert db.scalar(select(func.count()).select_from(AnalystPermission)) == 1
        assert db.scalar(select(func.count()).select_from(FieldPermission)) == 1
        assert db.scalar(select(func.count()).select_from(ObuAuMapping)) == 1
        assert db.scalar(select(func.count()).select_from(OwnerGroupMapping)) == 1
        assert db.scalar(select(func.count()).select_from(Manager)) == 1

        history = db.scalars(
            select(EcoHistory).order_by(EcoHistory.created_at, EcoHistory.field_key)
        ).all()
        original = next(row for row in history if row.field_key == "title")
        audit = next(row for row in history if row.field_key == "bulk_delete_all")
        assert original.eco_id == old_eco_id
        assert original.eco_code == "ECO-TO-CLEAR"
        assert audit.eco_id is None
        assert audit.old_value == "1"
        assert audit.action == "deleted"
        assert audit.user_email == ADMIN.email
        assert audit.user_name == ADMIN.full_name


def test_admin_can_clear_an_already_empty_database(isolated_context):
    client, _, session_factory, _ = isolated_context

    response = client.request(
        "DELETE",
        DELETE_ALL_PATH,
        json={"confirmation": "EXCLUIR"},
    )

    assert response.status_code == 200
    assert response.json() == {"deleted_rows": 0}
    with session_factory() as db:
        audit = db.scalar(
            select(EcoHistory).where(
                EcoHistory.field_key == "bulk_delete_all"
            )
        )
        assert audit is not None
        assert audit.old_value == "0"


def test_analyst_is_forbidden_and_unauthenticated_request_is_rejected(
    isolated_context,
):
    client, state, _, _ = isolated_context
    state.user = SimpleNamespace(
        role="analyst",
        email="analyst@example.com",
        full_name="Analyst",
    )
    denied = client.request(
        "DELETE",
        DELETE_ALL_PATH,
        json={"confirmation": "EXCLUIR"},
    )
    assert denied.status_code == 403

    previous_override = app.dependency_overrides.pop(current_user)
    try:
        unauthenticated = TestClient(app).request(
            "DELETE",
            DELETE_ALL_PATH,
            json={"confirmation": "EXCLUIR"},
        )
    finally:
        app.dependency_overrides[current_user] = previous_override
    assert unauthenticated.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"confirmation": "EXCLUIR "}, {"confirmation": "APAGAR"}],
)
def test_invalid_confirmation_does_not_delete_records(
    isolated_context,
    payload,
):
    client, _, session_factory, _ = isolated_context
    seed_related_data(session_factory)

    response = client.request(
        "DELETE",
        DELETE_ALL_PATH,
        json=payload,
    )

    assert response.status_code == 422
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Eco)) == 1
        assert db.scalar(
            select(func.count()).select_from(EcoHistory)
        ) == 1


def test_service_rejects_invalid_confirmation_and_non_admin():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        admin_service = EcoService(db, ADMIN)
        with pytest.raises(HTTPException) as invalid:
            admin_service.delete_all("EXCLUIR ")
        assert invalid.value.status_code == 422

        analyst_service = EcoService(
            db,
            SimpleNamespace(role="analyst"),
        )
        with pytest.raises(HTTPException) as denied:
            analyst_service.delete_all("EXCLUIR")
        assert denied.value.status_code == 403
    engine.dispose()


def test_postgresql_uses_table_write_lock_and_one_bulk_delete():
    statements = []
    events = []
    commits = []
    rollbacks = []

    class FakeDatabase:
        def get_bind(self):
            return SimpleNamespace(
                dialect=SimpleNamespace(name="postgresql"),
            )

        def execute(self, statement):
            statements.append(str(statement))

        def scalar(self, _statement):
            return 7

        def commit(self):
            commits.append(True)

        def rollback(self):
            rollbacks.append(True)

    service = EcoService.__new__(EcoService)
    service.user = ADMIN
    service.db = FakeDatabase()
    service.history = SimpleNamespace(add=events.append)

    result = service.delete_all("EXCLUIR")

    assert result == {"deleted_rows": 7}
    assert statements[0] == "LOCK TABLE ecos IN ACCESS EXCLUSIVE MODE"
    assert statements[1].upper().startswith("DELETE FROM ECOS")
    assert len(statements) == 2
    assert commits == [True]
    assert rollbacks == []
    assert events[0].field_key == "bulk_delete_all"
    assert events[0].old_value == "7"


def test_delete_all_rolls_back_ecos_and_audit_on_commit_failure():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    with session_factory() as db:
        db.add(Eco(eco="ECO-ROLLBACK", item=1, position=1))
        db.commit()

    with session_factory() as db:
        def fail_commit(_session):
            raise RuntimeError("commit failure")

        event.listen(db, "before_commit", fail_commit)
        try:
            with pytest.raises(RuntimeError, match="commit failure"):
                EcoService(db, ADMIN).delete_all("EXCLUIR")
        finally:
            event.remove(db, "before_commit", fail_commit)

    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Eco)) == 1
        assert db.scalar(select(func.count()).select_from(EcoHistory)) == 0
    engine.dispose()


def test_delete_all_serializes_a_concurrent_create(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'delete-all-isolated.db'}",
        connect_args={"check_same_thread": False, "timeout": 5},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    with session_factory() as db:
        db.add(Eco(eco="ECO-BEFORE-CLEAR", item=1, position=1))
        db.commit()

    delete_started = threading.Event()
    allow_delete = threading.Event()
    insert_attempted = threading.Event()
    insert_finished = threading.Event()
    delete_result = {}
    failures = []

    def gate_database_statements(
        _conn,
        _cursor,
        statement,
        _params,
        _context,
        _many,
    ):
        normalized = statement.lstrip().upper()
        if normalized.startswith("DELETE FROM ECOS"):
            delete_started.set()
            if not allow_delete.wait(timeout=5):
                raise TimeoutError("test did not release the delete")
        elif normalized.startswith("INSERT INTO ECOS"):
            insert_attempted.set()

    event.listen(engine, "before_cursor_execute", gate_database_statements)

    def delete_worker():
        try:
            with session_factory() as db:
                delete_result.update(
                    EcoService(db, ADMIN).delete_all("EXCLUIR")
                )
        except Exception as exc:  # surfaced to the test thread below
            failures.append(exc)

    def create_worker():
        try:
            with session_factory() as db:
                db.add(Eco(eco="ECO-AFTER-CLEAR", item=1, position=1))
                db.commit()
                insert_finished.set()
        except Exception as exc:  # surfaced to the test thread below
            failures.append(exc)

    delete_thread = threading.Thread(target=delete_worker)
    create_thread = threading.Thread(target=create_worker)
    delete_thread.start()
    try:
        assert delete_started.wait(timeout=5)
        create_thread.start()
        assert insert_attempted.wait(timeout=5)
        assert not insert_finished.wait(timeout=0.15)
    finally:
        allow_delete.set()
        delete_thread.join(timeout=5)
        if create_thread.ident is not None:
            create_thread.join(timeout=5)
        event.remove(engine, "before_cursor_execute", gate_database_statements)

    assert not delete_thread.is_alive()
    assert not create_thread.is_alive()
    assert failures == []
    assert delete_result == {"deleted_rows": 1}
    assert insert_finished.is_set()

    with session_factory() as db:
        ecos = db.scalars(select(Eco)).all()
        assert [eco.eco for eco in ecos] == ["ECO-AFTER-CLEAR"]
        audit = db.scalar(
            select(EcoHistory).where(
                EcoHistory.field_key == "bulk_delete_all"
            )
        )
        assert audit.old_value == "1"
    engine.dispose()
