"""Gemeinsame Abhängigkeiten der HTTP-Anwendung."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Request

from cofon.config import TenantBundle, load_tenant, tenant_ids


@dataclass
class AppContext:
    bundles: dict[str, TenantBundle]
    store: Callable[[str], Any]
    ping: Callable[[], bool] = lambda: True


def load_bundles(root: Path) -> dict[str, TenantBundle]:
    return {tenant_id: load_tenant(root, tenant_id) for tenant_id in tenant_ids(root)}


def context(request: Request) -> AppContext:
    return request.app.state.context
