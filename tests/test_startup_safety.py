"""Startup safety tests proving app.main never auto-creates tables in production mode."""

from __future__ import annotations

import importlib
import sys
from unittest.mock import MagicMock

from app import config, main


def test_auto_create_tables_disabled_by_default() -> None:
    assert config.settings.AUTO_CREATE_TABLES is False
    assert main.is_auto_schema_creation_enabled() is False


def test_app_main_reload_does_not_call_create_all_when_disabled(monkeypatch) -> None:
    mock_create_all = MagicMock()
    monkeypatch.setattr(main.Base.metadata, "create_all", mock_create_all)
    monkeypatch.setattr(config.settings, "AUTO_CREATE_TABLES", False)

    importlib.reload(main)

    assert mock_create_all.call_count == 0
    openapi_paths = set(main.app.openapi().get("paths", {}).keys())
    assert "/" in openapi_paths
    assert "/api/v1/discovery/search" in openapi_paths
    assert "/api/ai/property-search" in openapi_paths
    assert "app.routers.discovery" in sys.modules
