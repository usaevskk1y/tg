"""Асинхронный клиент для публичной папки Яндекс Диска."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List

import httpx

logger = logging.getLogger(__name__)

YADISK_RESOURCES_API = "https://cloud-api.yandex.net/v1/disk/public/resources"
YADISK_DOWNLOAD_API = "https://cloud-api.yandex.net/v1/disk/public/resources/download"


@dataclass(frozen=True)
class RemoteFile:
    name: str
    path: str
    modified: str
    md5: str
    size: int


async def list_xlsx_files(public_url: str, timeout: float = 30.0) -> List[RemoteFile]:
    """Возвращает список .xlsx файлов в корне публичной папки Яндекс Диска."""
    files: List[RemoteFile] = []
    offset = 0
    limit = 200

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        while True:
            resp = await client.get(
                YADISK_RESOURCES_API,
                params={
                    "public_key": public_url,
                    "limit": limit,
                    "offset": offset,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            embedded = data.get("_embedded") or {}
            items = embedded.get("items") or []

            for item in items:
                if item.get("type") != "file":
                    continue
                name: str = item.get("name", "")
                if not name.lower().endswith(".xlsx") or name.startswith("~$"):
                    continue
                files.append(
                    RemoteFile(
                        name=name,
                        path=item.get("path", f"/{name}"),
                        modified=item.get("modified", ""),
                        md5=item.get("md5", ""),
                        size=int(item.get("size", 0)),
                    )
                )

            total = int(embedded.get("total", len(items)))
            offset += len(items)
            if not items or offset >= total:
                break

    return files


async def download_file(
    public_url: str, remote_path: str, dest_path: Path, timeout: float = 60.0
) -> Path:
    """Скачивает файл из публичной папки Яндекс Диска в dest_path."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        resp = await client.get(
            YADISK_DOWNLOAD_API,
            params={"public_key": public_url, "path": remote_path},
        )
        resp.raise_for_status()
        href = resp.json()["href"]

        async with client.stream("GET", href) as dl_resp:
            dl_resp.raise_for_status()
            with tmp_path.open("wb") as f:
                async for chunk in dl_resp.aiter_bytes(chunk_size=65536):
                    f.write(chunk)

    tmp_path.replace(dest_path)
    logger.info("Скачан файл %s -> %s", remote_path, dest_path.name)
    return dest_path
