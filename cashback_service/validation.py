"""Shared entry normalization for web and MCP writes."""

import re
from . import catalog


def limit_string(raw: object, field: str, maxlen: int) -> str:
    value = str(raw if raw is not None else "").strip()
    if len(value) > maxlen:
        raise ValueError(f"Поле «{field}» слишком длинное")
    return value


def normal_entries(items: object) -> list[dict]:
    if not isinstance(items, list) or len(items) > 40:
        raise ValueError("Допустимо до 40 категорий на банк")
    clean = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Некорректная категория")
        category = limit_string(item.get("category"), "Категория", 100)
        cashback = limit_string(item.get("cashback"), "Процент", 24)
        if not category or not cashback:
            raise ValueError("Категория и процент обязательны")
        match = re.fullmatch(r"([0-9]{1,3}(?:[.,][0-9]{1,2})?)\s*%?", cashback)
        if not match or float(match.group(1).replace(",", ".")) > 100:
            raise ValueError(f"Укажите процент от 0 до 100: {category}")
        cashback = f"{match.group(1).replace('.', ',')}%"
        key = catalog.norm(category)
        if key in seen:
            raise ValueError(f"Повторяется категория: {category}")
        seen.add(key)
        clean.append(
            {
                "category": category,
                "cashback": cashback,
                "limit": limit_string(
                    item.get("limit", item.get("limit_text")), "Лимит", 160
                ),
                "conditions": limit_string(item.get("conditions"), "Условия", 250),
                "note": limit_string(item.get("note"), "Примечание", 250),
            }
        )
    return clean
