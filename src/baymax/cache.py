"""Guarda em disco o que é caro gerar, como análises e planos do Gemini."""

from __future__ import annotations

import hashlib
import threading
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

Item = TypeVar("Item", bound=BaseModel)


class ModelCache:
    def __init__(self, folder: Path):
        self._folder = folder
        self._locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

    def get(self, key: tuple[str, ...], kind: type[Item]) -> Item | None:
        try:
            return kind.model_validate_json(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            return None

    def get_or_create(
        self,
        key: tuple[str, ...],
        kind: type[Item],
        create: Callable[[], Item],
        fresh: Callable[[Item], bool] = lambda item: True,
    ) -> Item:
        # A trava evita gastar a cota duas vezes se o mesmo pedido chegar em paralelo.
        with self._locks[self._path(key).name]:
            item = self.get(key, kind)
            if item is None or not fresh(item):
                item = create()
                self._folder.mkdir(parents=True, exist_ok=True)
                self._path(key).write_text(item.model_dump_json(), encoding="utf-8")
            return item

    def _path(self, key: tuple[str, ...]) -> Path:
        digest = hashlib.sha256("\0".join(key).encode()).hexdigest()[:32]
        return self._folder / f"{digest}.json"
