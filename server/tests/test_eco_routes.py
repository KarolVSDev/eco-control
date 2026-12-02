import pytest
from fastapi.testclient import TestClient

from app.config.database import get_db
from app.services.eco_import_service import EcoImportService
from app.services.eco_service import EcoService
from app.utils.security import current_user
from main import app


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("delete", "/api/v1/ecos/31", {}),
        ("patch", "/api/v1/ecos/31", {"json": {"status": "RELEASED"}}),
    ],
)
def test_eco_routes_reject_item_number_as_uuid(method, path, kwargs):
    overrides_before = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[current_user] = lambda: object()

    try:
        response = getattr(TestClient(app), method)(path, **kwargs)
    finally:
        app.dependency_overrides = overrides_before

    assert response.status_code == 422


def test_import_route_delegates_xlsx_to_service(monkeypatch):
    overrides_before = app.dependency_overrides.copy()
    database = object()
    app.dependency_overrides[get_db] = lambda: database
    app.dependency_overrides[current_user] = lambda: object()
    captured = {}

    def fake_import_file(service, content, filename):
        captured["db"] = service.db
        captured["content"] = content
        captured["filename"] = filename
        return {"imported_rows": 1}

    monkeypatch.setattr(
        EcoImportService,
        "import_file",
        fake_import_file,
    )

    try:
        response = TestClient(app).post(
            "/api/v1/ecos/import",
            files={
                "file": (
                    "controle.xlsx",
                    b"xlsx-content",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
    finally:
        app.dependency_overrides = overrides_before

    assert response.status_code == 200
    assert response.json() == {"imported_rows": 1}
    assert captured == {
        "db": database,
        "content": b"xlsx-content",
        "filename": "controle.xlsx",
    }


def test_preview_route_passes_classification_and_page(monkeypatch):
    overrides_before = app.dependency_overrides.copy()
    database = object()
    app.dependency_overrides[get_db] = lambda: database
    app.dependency_overrides[current_user] = lambda: object()
    captured = {}
    preview_response = {
        "file_name": "controle.xlsx",
        "sheet": "CTRL GERAL",
        "header_row": 7,
        "total_rows": 1001,
        "valid_rows": 1001,
        "new_rows": 0,
        "update_rows": 0,
        "conflict_rows": 1,
        "duplicate_rows": 0,
        "error_rows": 0,
        "warning_rows": 0,
        "can_import": False,
        "preview_limit": 1000,
        "preview_mode": "FILTERED",
        "preview_filter": "CONFLICT",
        "preview_page": 2,
        "preview_pages_total": 2,
        "preview_has_more": False,
        "preview_rows_total": 1001,
        "preview_rows_count": 1,
        "preview_truncated": True,
        "rows": [{
            "excel_row": 1008,
            "source_item": 1001,
            "eco": "ECO-1001",
            "action": "CONFLICT",
            "data": {"obu": "NW1"},
            "errors": ["Conflito de teste"],
            "warnings": [],
            "existing": {
                "id": "existing-1001",
                "item": 1001,
                "eco": "ECO-OLD",
                "obu": "NW1",
            },
        }],
    }

    def fake_preview(service, content, filename, **kwargs):
        captured.update({
            "db": service.db,
            "content": content,
            "filename": filename,
            **kwargs,
        })
        return preview_response

    monkeypatch.setattr(EcoImportService, "preview", fake_preview)

    try:
        response = TestClient(app).post(
            "/api/v1/ecos/import/preview",
            params={"classification": "CONFLICT", "page": 2},
            files={
                "file": (
                    "controle.xlsx",
                    b"xlsx-content",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
    finally:
        app.dependency_overrides = overrides_before

    assert response.status_code == 200
    assert captured == {
        "db": database,
        "content": b"xlsx-content",
        "filename": "controle.xlsx",
        "classification": "CONFLICT",
        "page": 2,
    }
    assert response.json()["preview_rows_total"] == 1001
    assert response.json()["rows"][0]["existing"]["eco"] == "ECO-OLD"


def test_selected_delete_route_delegates_to_service(monkeypatch):
    overrides_before = app.dependency_overrides.copy()
    database = object()
    eco_id = "aa0eeeb2-9ddb-4f5e-8ee6-1611ee88077a"
    app.dependency_overrides[get_db] = lambda: database
    app.dependency_overrides[current_user] = lambda: object()
    captured = {}

    def fake_delete_many(service, ids):
        captured["db"] = service.db
        captured["ids"] = ids
        return {"deleted_rows": len(ids)}

    monkeypatch.setattr(
        EcoService,
        "delete_many",
        fake_delete_many,
    )

    try:
        response = TestClient(app).post(
            "/api/v1/ecos/bulk-delete",
            json={"ids": [eco_id]},
        )
    finally:
        app.dependency_overrides = overrides_before

    assert response.status_code == 200
    assert response.json() == {"deleted_rows": 1}
    assert captured["db"] is database
    assert str(captured["ids"][0]) == eco_id
