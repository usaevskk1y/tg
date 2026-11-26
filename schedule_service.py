"""Сервис синхронизации расписания с Яндекс Диском и форматирования ответов."""

from __future__ import annotations

import html
import logging
import random
from datetime import date, datetime
from typing import Dict, List, Optional, Set

from config import Config
from parser import (
    DaySchedule,
    Lesson,
    expand_group_aliases,
    normalize_group_key,
    parse_xlsx_schedule,
)
from storage import Storage
from yadisk import download_file, list_xlsx_files

logger = logging.getLogger(__name__)

# Случайные эмоции для предметов и преподавателей (кроме 👉 и 👇)
RANDOM_EMOJIS = [
    "☠️",
    "💅",
    "🔥",
    "💀",
    "⚡",
    "😈",
    "👀",
    "🗿",
    "🤡",
    "💣",
    "🚀",
    "🎯",
    "🧠",
    "📚",
    "✨",
    "🥶",
    "🫡",
    "🤯",
    "😎",
    "👾",
]


def _pick_emoji() -> str:
    return random.choice(RANDOM_EMOJIS)


class ScheduleService:
    def __init__(self, config: Config, storage: Storage) -> None:
        self.config = config
        self.storage = storage
        self.schedules: Dict[date, DaySchedule] = {}
        self.canonical_groups: List[str] = []
        self.individual_groups: List[str] = []
        self.alias_map: Dict[str, str] = {}
        self.last_sync_at: Optional[datetime] = None

    def load_cached_schedules(self) -> None:
        """Загружает все уже скачанные .xlsx файлы из локального кэша."""
        parsed: List[DaySchedule] = []
        for path in sorted(self.config.cache_dir.glob("*.xlsx")):
            try:
                day = parse_xlsx_schedule(path, default_year=self._now().year)
                if day:
                    parsed.append(day)
            except Exception:
                logger.exception("Ошибка при чтении кэша %s", path.name)
        self._rebuild_index(parsed)

    def _now(self) -> datetime:
        return datetime.now(self.config.timezone)

    def _rebuild_index(self, parsed_days: List[DaySchedule]) -> None:
        by_date: Dict[date, DaySchedule] = {}
        # Сначала обычные файлы, затем файлы с изменениями (поверх)
        ordered = sorted(parsed_days, key=lambda d: (d.schedule_date, d.is_changes_file))
        for day in ordered:
            existing = by_date.get(day.schedule_date)
            if existing is None or not day.is_changes_file:
                by_date[day.schedule_date] = DaySchedule(
                    schedule_date=day.schedule_date,
                    date_label=day.date_label,
                    week_label=day.week_label or (existing.week_label if existing else ""),
                    source_file=day.source_file,
                    is_changes_file=day.is_changes_file,
                    groups={k: list(v) for k, v in day.groups.items()},
                )
            else:
                for g_name, lessons in day.groups.items():
                    if lessons:
                        existing.groups[g_name] = list(lessons)

        self.schedules = by_date

        all_names: Set[str] = set()
        for day in by_date.values():
            all_names.update(day.groups.keys())

        self.canonical_groups = sorted(all_names)
        alias_map: Dict[str, str] = {}
        individual: Set[str] = set()
        for g in self.canonical_groups:
            aliases = expand_group_aliases(g)
            # Если группа совмещённая (например ИС-31,35 -> ['ИС-31,35', 'ИС-31', 'ИС-35']),
            # в список для выбора добавляем каждую группу по отдельности!
            if len(aliases) > 1:
                for sub_g in aliases[1:]:
                    individual.add(sub_g)
            else:
                individual.add(g)

            for alias in aliases:
                alias_map[normalize_group_key(alias)] = g

        self.individual_groups = sorted(individual)
        self.alias_map = alias_map

    async def sync(self) -> Dict[date, Set[str]]:
        """
        Проверяет Яндекс Диск, скачивает новые/изменённые файлы и обновляет индекс.
        Возвращает {дата: {затронутые_группы}} для актуальных (сегодня и будущих) дат.
        """
        remote_files = await list_xlsx_files(self.config.yadisk_public_url)
        known_states = self.storage.get_all_file_states()
        had_initial_state = len(known_states) > 0

        today = self._now().date()
        changed_dates: Dict[date, Set[str]] = {}

        for rf in remote_files:
            prev = known_states.get(rf.path)
            local_path = self.config.cache_dir / rf.name
            needs_download = (
                prev is None
                or prev[0] != rf.modified
                or prev[1] != rf.md5
                or not local_path.exists()
            )
            if not needs_download:
                continue

            await download_file(self.config.yadisk_public_url, rf.path, local_path)
            day = parse_xlsx_schedule(local_path, default_year=today.year)
            date_iso = day.schedule_date.isoformat() if day else ""
            self.storage.upsert_file_state(rf.path, rf.modified, rf.md5, date_iso)

            if day and had_initial_state and day.schedule_date >= today:
                affected = changed_dates.setdefault(day.schedule_date, set())
                if day.is_changes_file:
                    affected.update(g for g, ls in day.groups.items() if ls)
                else:
                    affected.update(day.groups.keys())

        self.load_cached_schedules()
        self.last_sync_at = self._now()
        return changed_dates

    def resolve_group(self, query: str) -> Optional[str]:
        return self.alias_map.get(normalize_group_key(query))

    def is_known_group(self, query: str) -> bool:
        return normalize_group_key(query) in self.alias_map

    def get_group_prefixes(self) -> List[str]:
        prefixes: Set[str] = set()
        for g in self.individual_groups:
            prefix = g.split("-", 1)[0].strip()
            if prefix:
                prefixes.add(prefix)
        return sorted(prefixes)

    def get_groups_by_prefix(self, prefix: str) -> List[str]:
        return [
            g for g in self.individual_groups if g.split("-", 1)[0].strip() == prefix
        ]

    def get_available_dates(self) -> List[date]:
        return sorted(self.schedules.keys())

    def format_schedule(self, target_date: date, group_display: str) -> str:
        canonical = self.resolve_group(group_display) or group_display
        day = self.schedules.get(target_date)
        if day is None:
            return (
                f"📅 На <b>{target_date.strftime('%d.%m.%Y')}</b> "
                f"расписание для <b>{html.escape(group_display)}</b> ещё не выложено."
            )

        lessons = day.groups.get(canonical)
        header = f"📅 <b>{html.escape(day.date_label)}</b>"
        if day.week_label:
            header += f" • {html.escape(day.week_label)}"
        header += f"\n👥 Группа: <b>{html.escape(group_display)}</b>\n"

        if not lessons:
            return header + "\nПар нет, отдыхай 😴"

        by_pair: Dict[int, List[Lesson]] = {}
        for lesson in lessons:
            by_pair.setdefault(lesson.pair_num, []).append(lesson)

        lines: List[str] = [header]
        for pair_num in sorted(by_pair.keys()):
            pair_lessons = sorted(
                by_pair[pair_num], key=lambda l: (l.subgroup or 0)
            )
            lines.append(f"<b>{pair_num} пара</b>")
            for lesson in pair_lessons:
                sub_prefix = (
                    f"({lesson.subgroup} подгр.) "
                    if lesson.subgroup is not None
                    else ""
                )
                room = html.escape(lesson.room) if lesson.room else "—"
                subj = html.escape(lesson.subject.upper())
                teacher = html.escape(lesson.teacher) if lesson.teacher else "—"
                e_subj = _pick_emoji()
                e_teach = _pick_emoji()
                lines.append(
                    f"{sub_prefix}УЧИТСЯ ТУТ 👉<b>{room}</b> "
                    f"ПРЕДМЕТ ВО ТАКОЙ{e_subj}<b>{subj}</b> "
                    f"ПРЕПОД {e_teach}<b>{teacher}</b>"
                )

        return "\n".join(lines)
