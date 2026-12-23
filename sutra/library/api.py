"""The /api/library routes: list and search, open one item, show its files, delete it. On/off is in Settings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from sutra.library.models import Kind
from sutra.library.service import Library


def library_router(library: Library, services: Any) -> APIRouter:
    router = APIRouter(prefix="/api/library")

    def item_of(item_id: str):
        item = library.store.get(item_id)
        if item is None:
            raise HTTPException(404, f"unknown library item {item_id}")
        return item

    @router.get("")
    async def search(q: str = "", kind: Kind | None = None):
        return {"enabled": library.enabled, "items": [i.model_dump() for i in library.store.search(q, kind)]}

    @router.get("/{item_id}")
    async def get_item(item_id: str):
        return {**item_of(item_id).model_dump(), "folder": str(library.store.files_dir(item_id))}

    @router.post("/{item_id}/reveal")
    async def reveal(item_id: str):
        item_of(item_id)
        folder = library.store.files_dir(item_id)
        if not folder.is_dir():
            raise HTTPException(404, "this item has no files")
        if services.show_in_folder is None:
            raise HTTPException(501, "show in folder is not available")
        services.show_in_folder(folder)
        return {"ok": True}

    @router.delete("/{item_id}")
    async def delete(item_id: str):
        if not library.store.delete(item_id):
            raise HTTPException(404, f"unknown library item {item_id}")
        return {"ok": True}

    return router
