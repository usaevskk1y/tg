"""Telegram-бот расписания с админ-ключом, меню, уведомлением админу и автообновлением с Яндекс Диска."""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Set

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    User,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import Config, load_config
from parser import expand_group_aliases
from schedule_service import ScheduleService
from storage import Storage

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

AUTH_PROMPT = "АДМИН КЛЮЧ СУЧАРА БЕТА ТЕСТ ЗАКРЫТЫЙ"
WELCOME_CAPTION = "ЗДАРОВА, СМАРИ ГДЕ УЧИТСЯ ТУТ👇👇"
SUPPORT_TEXT = (
    "ДОНАТ\n"
    "@xrocket на @linadota2\n"
    "SOLANA - DmXp84SK1XFLhFJi1fZ7Dk5Fm2NCGtxVuyzd1DsGPfkc\n"
    "TRC20 - TCtxFE22nzmfTReYE5fn78P4NSnqrKE6gh\n"
    "ETHEREUM - 0x1E246Fa3d5fF66A9E0410f10dBa27fAa884A2627\n"
    "BTC - bc1qykzp2tdmzt67mhd44yfprp900c9ywk5z487jnx\n"
    "2202 2016 6518 0143 Морозова Екатерина Сергеевна СБЕРБАНК\n"
    "2200 7001 4829 3151  Козлов Максим Алексеевич ТБАНК\n"
    "2200 1556 9630 7442 Новиков Артём Сергеевич АЛЬФА-БАНК"
)


def build_main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📅 Расписание", callback_data="menu:schedule"),
                InlineKeyboardButton("💸 ПОДДЕРЖКА", callback_data="menu:support"),
            ]
        ]
    )


def _get_prefix(group_name: str) -> str:
    return group_name.split("-", 1)[0].strip()


def build_schedule_actions_keyboard(group_name: str) -> InlineKeyboardMarkup:
    prefix = _get_prefix(group_name)
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📅 Сегодня", callback_data="sched:today"),
                InlineKeyboardButton("📆 Завтра", callback_data="sched:tomorrow"),
            ],
            [
                InlineKeyboardButton("🗓 Все даты", callback_data="sched:dates"),
                InlineKeyboardButton("🔄 Обновить", callback_data="sched:refresh"),
            ],
            [
                InlineKeyboardButton("⬅️ Назад", callback_data=f"prefix:{prefix}"),
            ],
        ]
    )


def build_prefix_keyboard(service: ScheduleService) -> InlineKeyboardMarkup:
    prefixes = service.get_group_prefixes()
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for p in prefixes:
        row.append(InlineKeyboardButton(p, callback_data=f"prefix:{p}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")])
    return InlineKeyboardMarkup(rows)


def build_groups_keyboard(
    service: ScheduleService, prefix: str
) -> InlineKeyboardMarkup:
    groups = service.get_groups_by_prefix(prefix)
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for g in groups:
        row.append(InlineKeyboardButton(g, callback_data=f"setgroup:{g}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="sched:choose_group")])
    return InlineKeyboardMarkup(rows)


def build_dates_keyboard(service: ScheduleService, group_name: str) -> InlineKeyboardMarkup:
    dates = service.get_available_dates()
    recent_dates = dates[-12:]
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for d in recent_dates:
        row.append(
            InlineKeyboardButton(d.strftime("%d.%m"), callback_data=f"date:{d.isoformat()}")
        )
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    prefix = _get_prefix(group_name)
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data=f"prefix:{prefix}")])
    return InlineKeyboardMarkup(rows)


def build_support_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⬅️ Назад", callback_data="menu:main")]]
    )


def _get_services(
    context: ContextTypes.DEFAULT_TYPE,
) -> tuple[Config, Storage, ScheduleService]:
    return (
        context.bot_data["config"],
        context.bot_data["storage"],
        context.bot_data["schedule_service"],
    )


def _get_admin_id(config: Config, storage: Storage) -> Optional[int]:
    if config.admin_chat_id is not None:
        return config.admin_chat_id
    saved = storage.get_setting("admin_chat_id")
    if saved and saved.isdigit():
        return int(saved)
    return None


def _format_user_info(tg_user: User) -> str:
    uname = f"@{tg_user.username}" if tg_user.username else "без username"
    full_name = html.escape(tg_user.full_name or "Без имени")
    return f"{uname} ({full_name}, ID: <code>{tg_user.id}</code>)"


async def _notify_admin(
    context: ContextTypes.DEFAULT_TYPE,
    config: Config,
    storage: Storage,
    tg_user: User,
    event_text: str,
) -> None:
    admin_id = _get_admin_id(config, storage)
    if admin_id is None or admin_id == tg_user.id:
        return
    try:
        await context.bot.send_message(
            chat_id=admin_id,
            text=f"{event_text}: {_format_user_info(tg_user)}",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        logger.warning("Не удалось отправить уведомление админу %s", admin_id)


async def send_main_menu(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    config, _, _ = _get_services(context)
    chat = update.effective_chat
    if not chat:
        return

    if config.welcome_image_path.exists():
        with config.welcome_image_path.open("rb") as photo:
            await context.bot.send_photo(
                chat_id=chat.id,
                photo=photo,
                caption=WELCOME_CAPTION,
                reply_markup=build_main_menu_keyboard(),
            )
    else:
        await context.bot.send_message(
            chat_id=chat.id,
            text=WELCOME_CAPTION,
            reply_markup=build_main_menu_keyboard(),
        )


async def _safe_delete(msg) -> None:
    try:
        await msg.delete()
    except Exception:
        pass


async def _show_text_screen(
    query_msg, text: str, reply_markup: InlineKeyboardMarkup, parse_mode=None
) -> None:
    """Если переходим с фото-меню — удаляем фото и шлём текст; иначе редактируем текст."""
    if query_msg.photo:
        await _safe_delete(query_msg)
        await query_msg.chat.send_message(
            text=text, reply_markup=reply_markup, parse_mode=parse_mode
        )
    else:
        await query_msg.edit_text(
            text=text, reply_markup=reply_markup, parse_mode=parse_mode
        )


async def send_auth_prompt(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    config, _, _ = _get_services(context)
    if config.auth_prompt_image_path.exists():
        with config.auth_prompt_image_path.open("rb") as photo:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=AUTH_PROMPT,
            )
    else:
        await context.bot.send_message(chat_id=chat_id, text=AUTH_PROMPT)


def _log_user_action(
    storage: Storage, tg_user: User, action: str, detail: str = ""
) -> None:
    try:
        storage.touch_user(
            tg_user.id,
            tg_user.username or "",
            tg_user.full_name or "",
        )
        storage.log_activity(
            tg_user.id,
            tg_user.username or "",
            tg_user.full_name or "",
            action,
            detail,
        )
    except Exception:
        logger.exception("Не удалось записать лог активности")


def _build_admin_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📜 Последние действия", callback_data="adm:recent"),
                InlineKeyboardButton("👥 Пользователи", callback_data="adm:users"),
            ],
            [
                InlineKeyboardButton("📊 Статистика", callback_data="adm:stats"),
                InlineKeyboardButton("❌ Закрыть", callback_data="adm:close"),
            ],
        ]
    )


def _format_ts(ts_iso: str, tz) -> str:
    try:
        dt = datetime.fromisoformat(ts_iso).astimezone(tz)
        return dt.strftime("%d.%m %H:%M:%S")
    except Exception:
        return ts_iso[:16]


def _render_admin_stats(storage: Storage) -> str:
    st = storage.get_stats()
    return (
        "🛠 <b>АДМИН-ПАНЕЛЬ</b>\n\n"
        f"👤 Всего пользователей в базе: <b>{st['total_users']}</b>\n"
        f"🔓 Авторизовано по ключу: <b>{st['authed_users']}</b>\n"
        f"🖱 Всего записано действий: <b>{st['total_actions']}</b>"
    )


def _render_recent_activity(storage: Storage, tz) -> str:
    rows = storage.get_recent_activity(limit=25)
    if not rows:
        return "📜 Пока нет ни одного действия."
    lines = ["📜 <b>Последние 25 действий:</b>\n"]
    total_len = len(lines[0])
    for r in rows:
        t = _format_ts(r["ts"], tz)
        who = f"@{r['username']}" if r["username"] else html.escape(r["full_name"] or "Без имени")
        who = f"{who} [<code>{r['user_id']}</code>]"
        det = f" ({html.escape(r['detail'][:60])})" if r["detail"] else ""
        line = f"<code>{t}</code> | {who}: <b>{html.escape(r['action'])}</b>{det}"
        if total_len + len(line) + 1 > 3800:
            break
        lines.append(line)
        total_len += len(line) + 1
    return "\n".join(lines)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.message:
        return
    config, storage, _ = _get_services(context)
    _log_user_action(storage, update.effective_user, "/start")
    await _notify_admin(context, config, storage, update.effective_user, "👤 Запустил бота (/start)")

    user = storage.get_user(update.effective_user.id)
    if not user or not user.authorized:
        await send_auth_prompt(update.effective_chat.id, context)
        return

    await send_main_menu(update, context)


async def cmd_eblan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Скрытая админ-панель с проверкой пароля."""
    if not update.effective_user or not update.message:
        return
    config, storage, _ = _get_services(context)
    args = context.args or []

    if args and args[0] == config.access_key:
        context.user_data["eblan_authed"] = True
        context.user_data["awaiting_eblan_pass"] = False
        await update.message.reply_html(
            _render_admin_stats(storage),
            reply_markup=_build_admin_menu_keyboard(),
        )
        return

    if context.user_data.get("eblan_authed"):
        await update.message.reply_html(
            _render_admin_stats(storage),
            reply_markup=_build_admin_menu_keyboard(),
        )
        return

    context.user_data["awaiting_eblan_pass"] = True
    await update.message.reply_text("🔐 Введи пароль для входа в админ-панель:")


async def cmd_setadmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Позволяет вручную назначить себя админом: /setadmin <ключ>."""
    if not update.effective_user or not update.message:
        return
    config, storage, _ = _get_services(context)
    args = context.args or []
    if args and args[0] == config.access_key:
        storage.set_setting("admin_chat_id", str(update.effective_user.id))
        storage.authorize_user(
            update.effective_user.id, update.effective_user.username or ""
        )
        await update.message.reply_text("✅ Ты назначен админом! Уведомления о запусках будут приходить сюда.")
    else:
        await update.message.reply_text(AUTH_PROMPT)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not update.effective_user or not query.message:
        return
    await query.answer()

    config, storage, service = _get_services(context)
    data = query.data
    now = datetime.now(config.timezone)

    # Обработка кнопок админ-панели (/eblan)
    if data.startswith("adm:"):
        if not context.user_data.get("eblan_authed"):
            await query.message.reply_text("🔐 Сначала введи /eblan и пароль.")
            return
        if data == "adm:close":
            await _safe_delete(query.message)
            return
        if data == "adm:stats":
            await query.message.edit_text(
                _render_admin_stats(storage),
                reply_markup=_build_admin_menu_keyboard(),
                parse_mode=ParseMode.HTML,
            )
            return
        if data == "adm:recent":
            await query.message.edit_text(
                _render_recent_activity(storage, config.timezone),
                reply_markup=_build_admin_menu_keyboard(),
                parse_mode=ParseMode.HTML,
            )
            return
        if data == "adm:users":
            users = storage.get_all_users()
            if not users:
                await query.message.edit_text(
                    "👥 Пользователей пока нет.",
                    reply_markup=_build_admin_menu_keyboard(),
                )
                return
            rows: List[List[InlineKeyboardButton]] = []
            lines = ["👥 <b>Пользователи (нажми на человека, чтобы глянуть логи):</b>\n"]
            for u in users[:20]:
                label = f"@{u['username']}" if u["username"] else (html.escape(u.get("full_name") or "") or "Без имени")
                status = "✅" if u["authorized"] else "🔒"
                grp = u["group_name"] or "—"
                lines.append(f"{status} {label} [<code>{u['user_id']}</code>] | гр: <b>{html.escape(grp)}</b>")
                rows.append([InlineKeyboardButton(f"{status} {label} [{u['user_id']}] ({grp})", callback_data=f"adm:user:{u['user_id']}")])
            rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="adm:stats")])
            await query.message.edit_text(
                "\n".join(lines)[:3800],
                reply_markup=InlineKeyboardMarkup(rows),
                parse_mode=ParseMode.HTML,
            )
            return
        if data.startswith("adm:user:"):
            uid = int(data.split(":")[2])
            acts = storage.get_user_activity(uid, limit=20)
            lines = [f"🕵️ <b>Последние действия пользователя <code>{uid}</code>:</b>\n"]
            if not acts:
                lines.append("Действий пока нет.")
            for a in acts:
                t = _format_ts(a["ts"], config.timezone)
                det = f" ({html.escape(a['detail'])})" if a["detail"] else ""
                lines.append(f"<code>{t}</code> — <b>{html.escape(a['action'])}</b>{det}")
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад к списку", callback_data="adm:users")]])
            await query.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode=ParseMode.HTML)
            return

    user = storage.get_user(update.effective_user.id)
    if not user or not user.authorized:
        await send_auth_prompt(query.message.chat.id, context)
        return

    _log_user_action(storage, update.effective_user, "нажал кнопку", data)

    if data == "menu:main":
        await _safe_delete(query.message)
        await send_main_menu(update, context)
        return

    if data == "menu:support":
        await _show_text_screen(
            query.message, SUPPORT_TEXT, reply_markup=build_support_keyboard()
        )
        return

    if data == "menu:schedule":
        await _show_text_screen(
            query.message,
            "Выбери отделение:",
            reply_markup=build_prefix_keyboard(service),
        )
        return

    if data == "sched:choose_group":
        await _show_text_screen(
            query.message,
            "Выбери отделение (или напиши группу текстом, например ИС-35):",
            reply_markup=build_prefix_keyboard(service),
        )
        return

    if data.startswith("prefix:"):
        prefix = data.split(":", 1)[1]
        await _show_text_screen(
            query.message,
            f"Выбери группу ({prefix}):",
            reply_markup=build_groups_keyboard(service, prefix),
        )
        return

    if data.startswith("setgroup:"):
        group_name = data.split(":", 1)[1]
        storage.set_user_group(
            update.effective_user.id,
            update.effective_user.username or "",
            group_name,
        )
        text = (
            f"✅ Группа <b>{html.escape(group_name)}</b> выбрана!\n\n"
            + service.format_schedule(now.date(), group_name)
        )
        await _show_text_screen(
            query.message,
            text,
            reply_markup=build_schedule_actions_keyboard(group_name),
            parse_mode=ParseMode.HTML,
        )
        return

    if data in ("sched:today", "sched:tomorrow"):
        if not user.group_name:
            await _show_text_screen(
                query.message,
                "Сначала выбери группу:",
                reply_markup=build_prefix_keyboard(service),
            )
            return
        target_date = (
            now.date() if data == "sched:today" else now.date() + timedelta(days=1)
        )
        await _show_text_screen(
            query.message,
            service.format_schedule(target_date, user.group_name),
            reply_markup=build_schedule_actions_keyboard(user.group_name),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "sched:dates":
        if not service.get_available_dates():
            await _show_text_screen(
                query.message,
                "Пока нет загруженных дат.",
                reply_markup=build_schedule_actions_keyboard(user.group_name or ""),
            )
            return
        await _show_text_screen(
            query.message,
            "Выбери дату:",
            reply_markup=build_dates_keyboard(service, user.group_name),
        )
        return

    if data.startswith("date:"):
        if not user.group_name:
            await _show_text_screen(
                query.message,
                "Сначала выбери группу:",
                reply_markup=build_prefix_keyboard(service),
            )
            return
        target_date = date.fromisoformat(data.split(":", 1)[1])
        await _show_text_screen(
            query.message,
            service.format_schedule(target_date, user.group_name),
            reply_markup=build_schedule_actions_keyboard(user.group_name),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "sched:refresh":
        try:
            changed = await service.sync()
            if changed:
                await _notify_subscribers(context.application, storage, service, changed)
            group_text = (
                service.format_schedule(now.date(), user.group_name)
                if user.group_name
                else "Расписание обновлено!"
            )
            prefix_msg = (
                f"🔄 Обновлено с Яндекс Диска!\n\n{group_text}"
                if changed
                else f"👌 Новых изменений на Яндекс Диске нет.\n\n{group_text}"
            )
            await _show_text_screen(
                query.message,
                prefix_msg,
                reply_markup=build_schedule_actions_keyboard(user.group_name or ""),
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            logger.exception("Ошибка при ручном обновлении")
            await _show_text_screen(
                query.message,
                f"⚠️ Не удалось проверить Яндекс Диск: {exc}",
                reply_markup=build_schedule_actions_keyboard(user.group_name or ""),
            )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text or not update.effective_user:
        return

    config, storage, service = _get_services(context)
    text = update.message.text.strip()

    # Проверка пароля от админ-панели (/eblan)
    if context.user_data.get("awaiting_eblan_pass"):
        context.user_data["awaiting_eblan_pass"] = False
        if text == config.access_key:
            context.user_data["eblan_authed"] = True
            await update.message.reply_html(
                _render_admin_stats(storage),
                reply_markup=_build_admin_menu_keyboard(),
            )
        else:
            await update.message.reply_text("❌ Неверный пароль от админ-панели.")
        return

    user = storage.get_user(update.effective_user.id)

    # Проверка админ-ключа
    if not user or not user.authorized:
        if text == config.access_key:
            if _get_admin_id(config, storage) is None:
                storage.set_setting("admin_chat_id", str(update.effective_user.id))
            storage.authorize_user(
                update.effective_user.id, update.effective_user.username or ""
            )
            _log_user_action(storage, update.effective_user, "ввёл ключ (доступ открыт)")
            await _notify_admin(
                context, config, storage, update.effective_user, "🔑 Ввёл админ-ключ"
            )
            await send_main_menu(update, context)
        else:
            _log_user_action(storage, update.effective_user, "неверный ключ", text)
            await send_auth_prompt(update.effective_chat.id, context)
        return

    _log_user_action(storage, update.effective_user, "написал текст", text)

    # Если авторизован и ввёл название группы текстом
    if service.is_known_group(text):
        display_name = text.strip().upper()
        storage.set_user_group(
            update.effective_user.id,
            update.effective_user.username or "",
            display_name,
        )
        now = datetime.now(config.timezone)
        await update.message.reply_html(
            f"✅ Группа <b>{html.escape(display_name)}</b> выбрана!\n\n"
            + service.format_schedule(now.date(), display_name),
            reply_markup=build_schedule_actions_keyboard(display_name),
        )
        return

    await send_main_menu(update, context)


async def _notify_subscribers(
    application: Application,
    storage: Storage,
    service: ScheduleService,
    changed_dates: Dict[date, Set[str]],
) -> None:
    """Рассылает уведомления авторизованным студентам, чьи группы обновились."""
    user_dates: Dict[int, List[tuple[date, str]]] = {}

    for target_date, groups in sorted(changed_dates.items()):
        for canonical_group in groups:
            aliases = expand_group_aliases(canonical_group)
            user_ids = storage.get_subscribers_for_groups(aliases)
            for uid in user_ids:
                user_dates.setdefault(uid, []).append((target_date, canonical_group))

    for uid, items in user_dates.items():
        user = storage.get_user(uid)
        display_group = user.group_name if (user and user.group_name) else items[0][1]
        seen: Set[date] = set()
        parts: List[str] = ["🔔 <b>Обновилось расписание!</b>\n"]
        for d, _ in items:
            if d in seen:
                continue
            seen.add(d)
            parts.append(service.format_schedule(d, display_group))
        msg = "\n\n".join(parts)
        try:
            await application.bot.send_message(
                chat_id=uid, text=msg, parse_mode=ParseMode.HTML
            )
        except Exception:
            logger.warning("Не удалось отправить уведомление пользователю %s", uid)


async def scheduled_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    _, storage, service = _get_services(context)
    try:
        changed = await service.sync()
        if changed:
            logger.info("Обнаружены обновления расписания: %s", list(changed.keys()))
            await _notify_subscribers(context.application, storage, service, changed)
    except Exception:
        logger.exception("Ошибка фоновой синхронизации с Яндекс Диском")


async def post_init(application: Application) -> None:
    service: ScheduleService = application.bot_data["schedule_service"]
    service.load_cached_schedules()
    try:
        await service.sync()
        logger.info(
            "Начальная синхронизация завершена. Дат: %d, отдельных групп: %d",
            len(service.schedules),
            len(service.individual_groups),
        )
    except Exception:
        logger.exception("Не удалось выполнить начальную синхронизацию с Яндекс Диском")


def main() -> None:
    config = load_config()
    if not config.bot_token or config.bot_token == "your_telegram_bot_token_here":
        raise SystemExit(
            "Ошибка: не задан BOT_TOKEN! Скопируй .env.example в .env и укажи токен от @BotFather."
        )

    storage = Storage(config.db_path)
    service = ScheduleService(config, storage)

    application = (
        Application.builder()
        .token(config.bot_token)
        .post_init(post_init)
        .build()
    )
    application.bot_data["config"] = config
    application.bot_data["storage"] = storage
    application.bot_data["schedule_service"] = service

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("setadmin", cmd_setadmin))
    application.add_handler(CommandHandler("eblan", cmd_eblan))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    if application.job_queue:
        application.job_queue.run_repeating(
            scheduled_sync_job,
            interval=config.poll_interval_seconds,
            first=config.poll_interval_seconds,
        )

    logger.info("Бот запущен (интервал проверки: %d сек)", config.poll_interval_seconds)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
