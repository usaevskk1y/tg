"""Парсер Excel-файлов расписания (.xlsx)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import openpyxl

DATE_RE = re.compile(r"(\d{2}\.\d{2}\.\d{4})")
SHORT_DATE_RE = re.compile(r"(\d{2}\.\d{2})")
WEEKDAY_RE = re.compile(r"\(([^)]+)\)")
WEEK_RE = re.compile(r"(Неделя\s*\d+\.?)", re.IGNORECASE)


@dataclass(frozen=True)
class Lesson:
    pair_num: int
    subject: str
    teacher: str = ""
    room: str = ""
    subgroup: Optional[int] = None  # None = вся группа, 1 или 2 = подгруппа


@dataclass
class DaySchedule:
    schedule_date: date
    date_label: str  # например: "27.11.2026 (пятница)"
    week_label: str  # например: "Неделя 1."
    source_file: str
    is_changes_file: bool = False
    groups: Dict[str, List[Lesson]] = field(default_factory=dict)


def normalize_group_key(name: str) -> str:
    """Нормализует ввод пользователя для поиска группы (верхний регистр, без лишних пробелов)."""
    cleaned = re.sub(r"\s+", "", name.strip().upper())
    return cleaned


def expand_group_aliases(canonical_name: str) -> List[str]:
    """Разворачивает 'ИС-31,35' или 'ЭМ-32.34,36' в список алиасов: ['ИС-31,35', 'ИС-31', 'ИС-35']."""
    canonical = canonical_name.strip()
    aliases = [canonical]
    m = re.match(r"^([А-ЯA-ZЁ]+)-([\d,\.]+)$", canonical, re.IGNORECASE)
    if m:
        prefix = m.group(1).upper()
        nums_part = m.group(2).replace(".", ",")
        parts = [p.strip() for p in nums_part.split(",") if p.strip()]
        if len(parts) > 1:
            for p in parts:
                aliases.append(f"{prefix}-{p}")
    return aliases


def _clean_str(val: object) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def _parse_header_meta(
    ws: openpyxl.worksheet.worksheet.Worksheet, file_path: Path, default_year: int
) -> Tuple[Optional[date], str, str]:
    header_parts = [
        _clean_str(ws.cell(r, 1).value) for r in range(1, min(4, ws.max_row + 1))
    ]
    header_text = " ".join(p for p in header_parts if p)

    parsed_date: Optional[date] = None
    m_full = DATE_RE.search(header_text)
    if m_full:
        try:
            parsed_date = datetime.strptime(m_full.group(1), "%d.%m.%Y").date()
        except ValueError:
            parsed_date = None

    if parsed_date is None:
        m_short = SHORT_DATE_RE.search(file_path.name)
        if m_short:
            try:
                d_day, d_month = map(int, m_short.group(1).split("."))
                parsed_date = date(default_year, d_month, d_day)
            except ValueError:
                parsed_date = None

    weekday_m = WEEKDAY_RE.search(header_text)
    weekday_str = weekday_m.group(1) if weekday_m else ""
    week_m = WEEK_RE.search(header_text)
    week_str = week_m.group(1) if week_m else ""

    if parsed_date:
        date_str = parsed_date.strftime("%d.%m.%Y")
        date_label = f"{date_str} ({weekday_str})" if weekday_str else date_str
    else:
        date_label = file_path.stem

    return parsed_date, date_label, week_str


def parse_xlsx_schedule(
    file_path: Path, default_year: Optional[int] = None
) -> Optional[DaySchedule]:
    """Парсит один .xlsx файл расписания и возвращает DaySchedule."""
    if default_year is None:
        default_year = datetime.now().year

    wb = openpyxl.load_workbook(file_path, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        parsed_date, date_label, week_label = _parse_header_meta(
            ws, file_path, default_year
        )
        if parsed_date is None:
            return None

        # Карта горизонтальных объединений: (row, col) -> max_col диапазона
        merged_max_col: Dict[Tuple[int, int], int] = {}
        for rng in ws.merged_cells.ranges:
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    merged_max_col[(r, c)] = rng.max_col

        # Находим все строки с заголовком "Группа:" (исключая "Подгруппа:")
        group_rows: List[Tuple[int, List[Tuple[int, str]]]] = []
        for r in range(1, ws.max_row + 1):
            label_col = None
            for c in range(1, min(5, ws.max_column + 1)):
                cell_low = _clean_str(ws.cell(r, c).value).lower()
                if "группа" in cell_low and "подгруппа" not in cell_low:
                    label_col = c
                    break
            if label_col is None:
                continue

            cols_in_row: List[Tuple[int, str]] = []
            for c in range(label_col + 1, ws.max_column + 1):
                val = _clean_str(ws.cell(r, c).value)
                if val:
                    cols_in_row.append((c, val))
            if cols_in_row:
                group_rows.append((r, cols_in_row))

        groups: Dict[str, List[Lesson]] = {}

        for idx, (g_row, g_cols) in enumerate(group_rows):
            next_g_row = (
                group_rows[idx + 1][0] if idx + 1 < len(group_rows) else ws.max_row + 1
            )

            for _, g_name in g_cols:
                groups.setdefault(g_name, [])

            r = g_row + 1
            while r < next_g_row:
                pair_raw = _clean_str(ws.cell(r, 1).value)
                if not pair_raw.isdigit():
                    r += 1
                    continue

                pair_num = int(pair_raw)
                teacher_row = r + 1 if r + 1 < next_g_row else r

                for col_start, g_name in g_cols:
                    subj_left = _clean_str(ws.cell(r, col_start).value)
                    span_end = merged_max_col.get((r, col_start), col_start)

                    # Вся группа: предмет объединён минимум на 3 колонки (c..c+2), ауд. в c+3
                    if subj_left and span_end >= col_start + 2:
                        room = _clean_str(ws.cell(r, col_start + 3).value)
                        teacher = (
                            _clean_str(ws.cell(teacher_row, col_start).value)
                            if teacher_row != r
                            else ""
                        )
                        groups[g_name].append(
                            Lesson(
                                pair_num=pair_num,
                                subject=subj_left,
                                teacher=teacher,
                                room=room,
                                subgroup=None,
                            )
                        )
                        continue

                    # Подгруппа 1 (c, c+1)
                    if subj_left:
                        room1 = _clean_str(ws.cell(r, col_start + 1).value)
                        teacher1 = (
                            _clean_str(ws.cell(teacher_row, col_start).value)
                            if teacher_row != r
                            else ""
                        )
                        groups[g_name].append(
                            Lesson(
                                pair_num=pair_num,
                                subject=subj_left,
                                teacher=teacher1,
                                room=room1,
                                subgroup=1,
                            )
                        )

                    # Подгруппа 2 (c+2, c+3)
                    subj_right = _clean_str(ws.cell(r, col_start + 2).value)
                    if subj_right:
                        room2 = _clean_str(ws.cell(r, col_start + 3).value)
                        teacher2 = (
                            _clean_str(ws.cell(teacher_row, col_start + 2).value)
                            if teacher_row != r
                            else ""
                        )
                        groups[g_name].append(
                            Lesson(
                                pair_num=pair_num,
                                subject=subj_right,
                                teacher=teacher2,
                                room=room2,
                                subgroup=2,
                            )
                        )

                r += 2 if teacher_row != r else 1

        is_changes = "изменен" in file_path.name.lower()
        return DaySchedule(
            schedule_date=parsed_date,
            date_label=date_label,
            week_label=week_label,
            source_file=file_path.name,
            is_changes_file=is_changes,
            groups=groups,
        )
    finally:
        wb.close()
