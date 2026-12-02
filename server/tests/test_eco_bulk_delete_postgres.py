"""Real PostgreSQL concurrency coverage for the destructive ECO cleanup."""

import os
import queue
import threading
import time
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, func, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import Delete
from sqlalchemy.sql.selectable import Select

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
from app.schemas.eco import EcoCreate, EcoUpdate
from app.schemas.eco_automation import EcoAutomationRequest
from app.services.eco_import_service import EcoImportService
from app.services.eco_service import EcoService
from test_eco_import_service import create_workbook


EXPECTED_DATABASE = "eco_control_integration_test"
EXPECTED_USER = "eco_test_user"
EXPECTED_HOSTS = {"localhost", "127.0.0.1"}
EXPECTED_PORT = 5435
DELETE_ALL_PHRASE = "EXCLUIR"


@pytest.fixture(scope="session")
def postgres_engine():
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        pytest.fail("DATABASE_URL não configurada para o PostgreSQL de integração.")

    url = make_url(database_url)
    if not (
        url.database == EXPECTED_DATABASE
        and url.host in EXPECTED_HOSTS
        and url.port == EXPECTED_PORT
        and url.username == EXPECTED_USER
    ):
        pytest.fail("BLOQUEADO: DATABASE_URL não aponta para o banco isolado permitido.")

    engine = create_engine(database_url, pool_size=8, max_overflow=0, pool_timeout=10)
    try:
        with engine.connect() as connection:
            identity = connection.execute(
                text(
                    "SELECT current_database(), current_user, "
                    "inet_server_port(), pg_is_in_recovery()"
                )
            ).one()
            if identity != (EXPECTED_DATABASE, EXPECTED_USER, 5432, False):
                pytest.fail("BLOQUEADO: identidade real do PostgreSQL não confere.")

            missing_tables = connection.execute(
                text(
                    "SELECT expected.table_name "
                    "FROM unnest(ARRAY["
                    "'ecos', 'eco_history', 'users', 'analyst_permissions', "
                    "'field_permissions', 'obu_au_mappings', "
                    "'owner_group_mappings', 'managers'"
                    "]) AS expected(table_name) "
                    "WHERE to_regclass('public.' || expected.table_name) IS NULL"
                )
            ).scalars().all()
            if missing_tables:
                pytest.fail(
                    "BLOQUEADO: faltam tabelas no banco de integração; "
                    "nenhuma migration será executada."
                )
            engine._integration_eco_relation_oid = connection.scalar(
                text("SELECT 'public.ecos'::regclass::oid")
            )

            eco_count = connection.scalar(
                select(func.count()).select_from(Eco)
            )
            if eco_count != 0:
                pytest.fail(
                    "BLOQUEADO: a tabela ecos do banco de integração não está vazia."
                )

        yield engine
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def require_empty_integration_ecos(postgres_engine):
    with postgres_engine.connect() as connection:
        count = connection.scalar(select(func.count()).select_from(Eco))
    if count != 0:
        pytest.fail(
            "BLOQUEADO: teste destrutivo recusado porque ecos contém dados residuais."
        )
    yield
    with postgres_engine.connect() as connection:
        count = connection.scalar(select(func.count()).select_from(Eco))
    if count != 0:
        pytest.fail(
            "O teste deixou ECOs no banco isolado; a limpeza de marcadores falhou."
        )


@pytest.fixture
def marker(postgres_engine):
    value = f"bulk-delete-it-{uuid.uuid4().hex}"
    yield value
    cleanup_marker(postgres_engine, value, item=item_number(value))
    with postgres_engine.begin() as connection:
        connection.execute(
            delete(Eco).where(Eco.eco == f"{eco_code(value)}-writer")
        )


def admin_for(marker):
    return SimpleNamespace(
        role="admin",
        email=f"{marker}@example.invalid",
        full_name="PostgreSQL Integration Admin",
    )


def eco_code(marker):
    return f"ECO-{marker}"


def item_number(marker):
    return 1_000_000 + (int(marker[-8:], 16) % 1_000_000)


def count_rows(session, model):
    return session.scalar(select(func.count()).select_from(model)) or 0


def seed_eco(engine, marker, *, item=None, title="before cleanup"):
    eco = Eco(
        eco=eco_code(marker),
        item=item if item is not None else item_number(marker),
        position=1,
        obu="NW1",
        title=title,
        product="integration fixture",
    )
    with Session(engine) as session:
        session.add(eco)
        session.commit()
        return eco.id, eco.item


def cleanup_marker(engine, marker, *, item=None):
    conditions = [Eco.eco == eco_code(marker)]
    if item is not None:
        conditions.append(Eco.item == item)

    with engine.begin() as connection:
        connection.execute(
            delete(EcoHistory).where(
                or_(
                    EcoHistory.eco_code == eco_code(marker),
                    EcoHistory.user_email == admin_for(marker).email,
                )
            )
        )
        connection.execute(delete(Eco).where(or_(*conditions)))
        connection.execute(
            delete(AnalystPermission).where(
                AnalystPermission.user_email == admin_for(marker).email
            )
        )
        connection.execute(
            delete(FieldPermission).where(
                FieldPermission.user_email == admin_for(marker).email
            )
        )
        connection.execute(
            delete(User).where(User.email == admin_for(marker).email)
        )
        connection.execute(
            delete(ObuAuMapping).where(ObuAuMapping.obu == f"IT-{marker[-20:]}")
        )
        connection.execute(
            delete(OwnerGroupMapping).where(
                OwnerGroupMapping.owner == f"{marker}@owner.invalid"
            )
        )
        connection.execute(
            delete(Manager).where(Manager.name == f"Manager {marker}")
        )


class PausingDeleteSession(Session):
    def __init__(self, *args, delete_reached=None, release_delete=None, **kwargs):
        self.delete_reached = delete_reached
        self.release_delete = release_delete
        super().__init__(*args, **kwargs)

    def execute(self, statement, *args, **kwargs):
        result = super().execute(statement, *args, **kwargs)
        if (
            isinstance(statement, Delete)
            and statement.table.name == "ecos"
            and self.delete_reached is not None
        ):
            self.delete_reached.set()
            if not self.release_delete.wait(timeout=15):
                raise TimeoutError("Teste não liberou a transação de limpeza.")
        return result


class PausingEcoReadSession(Session):
    def __init__(
        self,
        *args,
        read_reached=None,
        release_read=None,
        read_backend_pid=None,
        **kwargs,
    ):
        self.read_reached = read_reached
        self.release_read = release_read
        self.read_backend_pid = read_backend_pid
        self.paused_once = False
        super().__init__(*args, **kwargs)

    def execute(self, statement, *args, **kwargs):
        result = super().execute(statement, *args, **kwargs)
        if (
            not self.paused_once
            and isinstance(statement, Select)
            and "ecos" in str(statement).lower()
            and self.read_reached is not None
        ):
            self.paused_once = True
            if self.read_backend_pid is not None:
                self.read_backend_pid.append(
                    self.connection()
                    .exec_driver_sql("SELECT pg_backend_pid()")
                    .scalar_one()
                )
            self.read_reached.set()
            if not self.release_read.wait(timeout=15):
                raise TimeoutError("Teste não liberou a operação iniciada.")
        return result


def _wait_for_relation_lock(engine, pid, *, mode=None, blocker_pid=None, timeout=8):
    deadline = time.monotonic() + timeout
    query = text(
        "SELECT lock.mode, lock.granted, pg_blocking_pids(lock.pid) "
        "FROM pg_locks AS lock "
        "WHERE lock.pid = :pid AND lock.locktype = 'relation' "
        "AND lock.relation = :relation_oid"
    )
    while time.monotonic() < deadline:
        with engine.connect() as connection:
            locks = connection.execute(
                query,
                {
                    "pid": pid,
                    "relation_oid": engine._integration_eco_relation_oid,
                },
            ).all()
        for lock_mode, granted, blockers in locks:
            if mode is not None and lock_mode != mode:
                continue
            if blocker_pid is not None and blocker_pid not in blockers:
                continue
            if not granted:
                return lock_mode, blockers
        time.sleep(0.05)
    return None


def _relation_lock_snapshot(engine, *pids):
    if not pids:
        return []
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT activity.pid, activity.state, activity.wait_event_type, "
                "activity.wait_event, locks.mode, locks.granted, "
                "pg_blocking_pids(activity.pid) "
                "FROM pg_stat_activity AS activity "
                "LEFT JOIN pg_locks AS locks ON locks.pid = activity.pid "
                "AND locks.locktype = 'relation' "
                "AND locks.relation = :relation_oid "
                "WHERE activity.pid = ANY(:pids) "
                "ORDER BY activity.pid, locks.mode"
            ),
            {
                "pids": list(pids),
                "relation_oid": engine._integration_eco_relation_oid,
            },
        ).all()


def _wait_until_thread_finishes(thread, timeout=15):
    thread.join(timeout=timeout)
    return not thread.is_alive()


def _writer_operation(mode, session, marker, eco_id, item):
    admin = admin_for(marker)
    code = eco_code(marker)

    if mode == "rpa_create":
        return EcoService(session, admin).sync_automation(
            EcoAutomationRequest(eco=code, title="RPA after clear")
        )

    if mode == "excel_import":
        row = {
            "item": item,
            "product": "Excel after clear",
            "obu": "NW1",
            "owner": None,
            "item_type": "MEC",
            "eco_type": "REGULAR",
            "change_bom": "YES",
            "status": "RELEASED",
            "receb": "NORMAL",
            "eco": code,
            "change_reason": "PostgreSQL concurrency test",
            "hq_eco_release_date": date(2026, 1, 2),
            "az_eco_register_date": date(2026, 1, 5),
        }
        return EcoImportService(session, admin).import_file(
            create_workbook(rows=[row]),
            "concurrency.xlsx",
        )

    if mode == "manual_insert":
        return EcoService(session, admin).create(
            EcoCreate(eco=code, title="Manual after clear")
        )

    if mode == "manual_update":
        return EcoService(session, admin).update(
            eco_id,
            EcoUpdate(title="Manual update during clear"),
        )

    if mode == "manual_delete":
        return EcoService(session, admin).delete(eco_id)

    raise AssertionError(f"Modo de escrita desconhecido: {mode}")


def test_postgresql_delete_all_preserves_related_data_and_existing_history(
    postgres_engine, marker
):
    email = admin_for(marker).email
    code = eco_code(marker)
    obu = f"IT-{marker[-20:]}"
    owner = f"{marker}@owner.invalid"

    try:
        with Session(postgres_engine) as session:
            mapping_count = count_rows(session, ObuAuMapping)
            owner_count = count_rows(session, OwnerGroupMapping)
            eco = Eco(
                eco=code,
                item=item_number(marker),
                position=1,
                obu=obu,
                title="existing history must remain",
            )
            user = User(
                email=email,
                full_name="Preserved Integration User",
                hashed_password="not-a-real-login-hash",
                role="analyst",
                active=True,
            )
            session.add_all(
                [
                    eco,
                    user,
                    AnalystPermission(
                        user_email=email,
                        can_create_eco=True,
                        can_bulk_edit=True,
                        can_view_history=True,
                    ),
                    FieldPermission(
                        user_email=email,
                        field_key="title",
                        can_view=True,
                        can_edit=False,
                    ),
                    ObuAuMapping(obu=obu, au="IT-AU"),
                    OwnerGroupMapping(owner=owner, group_name="IT-GROUP"),
                    Manager(name=f"Manager {marker}"),
                ]
            )
            session.flush()
            old_eco_id = eco.id
            session.add(
                EcoHistory(
                    eco_id=eco.id,
                    eco_code=code,
                    item=eco.item,
                    field_key="title",
                    field_label="TITLE",
                    old_value="before",
                    new_value="existing history",
                    user_email=email,
                    user_name="Preserved Integration User",
                    action="updated",
                )
            )
            session.commit()

            result = EcoService(session, admin_for(marker)).delete_all(
                DELETE_ALL_PHRASE
            )

            assert result == {"deleted_rows": 1}
            assert count_rows(session, Eco) == 0
            assert count_rows(session, User) == 1
            assert count_rows(session, AnalystPermission) == 1
            assert count_rows(session, FieldPermission) == 1
            assert count_rows(session, ObuAuMapping) == mapping_count + 1
            assert count_rows(session, OwnerGroupMapping) == owner_count + 1
            assert count_rows(session, Manager) == 1

            history = session.scalars(
                select(EcoHistory)
                .where(
                    or_(
                        EcoHistory.eco_code == code,
                        (
                            (EcoHistory.field_key == "bulk_delete_all")
                            & (EcoHistory.user_email == email)
                        ),
                    )
                )
                .order_by(EcoHistory.field_key)
            ).all()
            old_record = next(row for row in history if row.field_key == "title")
            audit = next(
                row for row in history if row.field_key == "bulk_delete_all"
            )
            assert old_record.eco_id == old_eco_id
            assert old_record.old_value == "before"
            assert old_record.new_value == "existing history"
            assert audit.action == "deleted"
            assert audit.old_value == "1"
            assert audit.user_email == email
    finally:
        cleanup_marker(postgres_engine, marker, item=item_number(marker))


def test_postgresql_delete_all_on_empty_database_returns_zero_and_audits(
    postgres_engine, marker
):
    try:
        with Session(postgres_engine) as session:
            result = EcoService(session, admin_for(marker)).delete_all(
                DELETE_ALL_PHRASE
            )
            assert result == {"deleted_rows": 0}
            assert count_rows(session, Eco) == 0
            audit = session.scalar(
                select(EcoHistory).where(
                    EcoHistory.field_key == "bulk_delete_all",
                    EcoHistory.user_email == admin_for(marker).email,
                )
            )
            assert audit is not None
            assert audit.old_value == "0"
    finally:
        cleanup_marker(postgres_engine, marker)


def test_postgresql_rollback_restores_ecos_and_releases_waiting_writer(
    postgres_engine, marker
):
    seed_eco(postgres_engine, marker)
    delete_reached = threading.Event()
    release_failure = threading.Event()
    writer_started = threading.Event()
    writer_pid = []
    results = queue.Queue()

    def fail_audit(_entry):
        delete_reached.set()
        if not release_failure.wait(timeout=15):
            raise TimeoutError("Teste não liberou o erro de auditoria.")
        raise RuntimeError("falha injetada após DELETE, antes da auditoria")

    def run_clear():
        try:
            with PausingDeleteSession(
                bind=postgres_engine,
                delete_reached=delete_reached,
                release_delete=release_failure,
            ) as session:
                service = EcoService(session, admin_for(marker))
                service.history.add = fail_audit
                service.delete_all(DELETE_ALL_PHRASE)
        except Exception as exc:
            results.put(("clear", exc))
        else:
            results.put(("clear", None))

    def run_writer():
        try:
            with Session(postgres_engine) as session:
                writer_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
                writer_started.set()
                session.add(
                    Eco(
                        eco=f"{eco_code(marker)}-writer",
                        item=item_number(marker) + 1,
                        position=2,
                    )
                )
                session.commit()
        except Exception as exc:
            results.put(("writer", exc))
        else:
            results.put(("writer", None))

    clear_thread = threading.Thread(target=run_clear, daemon=True)
    writer_thread = threading.Thread(target=run_writer, daemon=True)
    clear_thread.start()
    try:
        assert delete_reached.wait(timeout=8), "DELETE não chegou ao PostgreSQL."
        writer_thread.start()
        assert writer_started.wait(timeout=5)
        assert _wait_for_relation_lock(
            postgres_engine,
            writer_pid[0],
            blocker_pid=None,
            timeout=8,
        ), "Cadastro concorrente não aguardou o lock da limpeza."
    finally:
        release_failure.set()
        _wait_until_thread_finishes(clear_thread)
        if writer_thread.ident is not None:
            _wait_until_thread_finishes(writer_thread)

    outcomes = {name: error for name, error in (results.get(), results.get())}
    assert isinstance(outcomes["clear"], RuntimeError)
    assert outcomes["writer"] is None
    try:
        with Session(postgres_engine) as session:
            assert session.scalar(
                select(Eco).where(Eco.eco == eco_code(marker))
            ) is not None
            assert session.scalar(
                select(Eco).where(Eco.eco == f"{eco_code(marker)}-writer")
            ) is not None
            assert session.scalar(
                select(EcoHistory).where(
                    EcoHistory.field_key == "bulk_delete_all",
                    EcoHistory.user_email == admin_for(marker).email,
                )
            ) is None
    finally:
        cleanup_marker(
            postgres_engine,
            marker,
            item=item_number(marker),
        )
        with postgres_engine.begin() as connection:
            connection.execute(
                delete(Eco).where(Eco.eco == f"{eco_code(marker)}-writer")
            )


@pytest.mark.parametrize(
    "mode",
    ["rpa_create", "excel_import", "manual_insert", "manual_update", "manual_delete"],
)
def test_postgresql_cleanup_serializes_live_write_entrypoints(
    postgres_engine, marker, mode
):
    eco_id, item = seed_eco(postgres_engine, marker)
    delete_reached = threading.Event()
    release_delete = threading.Event()
    writer_started = threading.Event()
    admin_pid = []
    writer_pid = []
    results = queue.Queue()

    def run_clear():
        try:
            with PausingDeleteSession(
                bind=postgres_engine,
                delete_reached=delete_reached,
                release_delete=release_delete,
            ) as session:
                admin_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
                results.put(("clear-pid", admin_pid[0]))
                result = EcoService(session, admin_for(marker)).delete_all(
                    DELETE_ALL_PHRASE
                )
                results.put(("clear", result))
        except Exception as exc:
            results.put(("clear-error", exc))

    def run_writer():
        try:
            with Session(postgres_engine) as session:
                writer_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
                writer_started.set()
                outcome = _writer_operation(mode, session, marker, eco_id, item)
                results.put(("writer", outcome))
        except HTTPException as exc:
            results.put(("writer-http", (exc.status_code, exc.detail)))
        except Exception as exc:
            results.put(("writer-error", exc))

    clear_thread = threading.Thread(target=run_clear, daemon=True)
    writer_thread = threading.Thread(target=run_writer, daemon=True)
    clear_thread.start()
    try:
        assert delete_reached.wait(timeout=8), "DELETE não chegou ao PostgreSQL."
        writer_thread.start()
        assert writer_started.wait(timeout=5)
        assert _wait_for_relation_lock(
            postgres_engine,
            writer_pid[0],
            blocker_pid=admin_pid[0],
            timeout=8,
        ), f"{mode} não aguardou o bloqueio administrativo."
    finally:
        release_delete.set()
        _wait_until_thread_finishes(clear_thread)
        if writer_thread.ident is not None:
            _wait_until_thread_finishes(writer_thread)

    entries = []
    while not results.empty():
        entries.append(results.get())
    by_name = {name: value for name, value in entries}
    assert by_name.get("clear-error") is None
    assert by_name["clear"] == {"deleted_rows": 1}

    if mode in {"manual_update", "manual_delete"}:
        assert by_name.get("writer-http", (None,))[0] == 404
        assert "writer-error" not in by_name
    else:
        assert "writer" in by_name, f"Operação concorrente falhou: {by_name}"
        with Session(postgres_engine) as session:
            created = session.scalar(
                select(Eco).where(
                    func.upper(Eco.eco) == eco_code(marker).upper()
                )
            )
            assert created is not None, (
                f"{mode} retornou sem persistir a ECO esperada: {by_name}"
            )
            if mode == "rpa_create":
                assert created.title == "RPA after clear"
            elif mode == "excel_import":
                assert created.product == "Excel after clear"
            else:
                assert created.title == "Manual after clear"

    try:
        cleanup_marker(postgres_engine, marker, item=item)
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(
                delete(Eco).where(Eco.eco == f"{eco_code(marker)}-writer")
            )


def test_postgresql_operation_started_before_cleanup_finishes_first(
    postgres_engine, marker
):
    eco_id, _ = seed_eco(postgres_engine, marker)
    read_reached = threading.Event()
    release_read = threading.Event()
    admin_started = threading.Event()
    writer_pid = []
    read_pid = []
    admin_pid = []
    results = queue.Queue()

    def run_rpa_update():
        try:
            with PausingEcoReadSession(
                bind=postgres_engine,
                read_reached=read_reached,
                release_read=release_read,
                read_backend_pid=read_pid,
            ) as session:
                writer_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
                result = EcoService(session, admin_for(marker)).sync_automation(
                    EcoAutomationRequest(
                        eco=eco_code(marker),
                        obu="NW1",
                        title="RPA completed before cleanup",
                    )
                )
                results.put(("rpa", result))
        except Exception as exc:
            results.put(("rpa-error", exc))

    def run_clear():
        try:
            with Session(postgres_engine) as session:
                admin_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
                admin_started.set()
                result = EcoService(session, admin_for(marker)).delete_all(
                    DELETE_ALL_PHRASE
                )
                results.put(("clear", result))
        except Exception as exc:
            results.put(("clear-error", exc))

    rpa_thread = threading.Thread(target=run_rpa_update, daemon=True)
    clear_thread = threading.Thread(target=run_clear, daemon=True)
    rpa_thread.start()
    try:
        assert read_reached.wait(timeout=8), "RPA não leu o ECO antes da limpeza."
        clear_thread.start()
        assert admin_started.wait(timeout=5)
        assert _wait_for_relation_lock(
            postgres_engine,
            admin_pid[0],
            mode="AccessExclusiveLock",
            blocker_pid=read_pid[0],
            timeout=8,
        ), (
            "A limpeza não aguardou a transação RPA já iniciada; "
            f"reader_pid={read_pid}, initial_pid={writer_pid}, "
            f"locks={_relation_lock_snapshot(postgres_engine, admin_pid[0], read_pid[0])}"
        )
    finally:
        release_read.set()
        _wait_until_thread_finishes(rpa_thread)
        if clear_thread.ident is not None:
            _wait_until_thread_finishes(clear_thread)

    entries = []
    while not results.empty():
        entries.append(results.get())
    by_name = {name: value for name, value in entries}
    assert by_name.get("rpa-error") is None
    assert by_name.get("clear-error") is None
    assert by_name["rpa"]["status"] == "updated"
    assert by_name["clear"] == {"deleted_rows": 1}
    try:
        with Session(postgres_engine) as session:
            assert session.get(Eco, eco_id) is None
            rpa_history = session.scalar(
                select(EcoHistory).where(
                    EcoHistory.eco_code == eco_code(marker),
                    EcoHistory.action == "updated",
                )
            )
            audit = session.scalar(
                select(EcoHistory).where(
                    EcoHistory.field_key == "bulk_delete_all",
                    EcoHistory.user_email == admin_for(marker).email,
                )
            )
            assert rpa_history is not None
            assert rpa_history.new_value == "RPA completed before cleanup"
            assert audit is not None
    finally:
        cleanup_marker(postgres_engine, marker, item=item_number(marker))
