"""Master weekly schedule and blocked dates/time slots management."""

from __future__ import annotations

from datetime import date
import re
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.db.models import WEEKDAY_NAMES_FULL
from bot.db.repository import CRMRepository
from bot.keyboards.callbacks import ScheduleCB
from bot.keyboards.common_kb import cancel_fsm_kb
from bot.keyboards.master_kb import blocked_slots_kb, schedule_day_kb, schedule_menu_kb
from bot.services.notifications import safe_edit_text
from bot.states.forms import ScheduleFormFSM

router = Router(name="master_schedule")

_TIME_RANGE_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]\d|2[0-3]):([0-5]\d)$")


def _parse_time_range(text: str) -> tuple[str, str] | None:
    m = _TIME_RANGE_RE.match(text.strip())
    if not m:
        return None
    s_h, s_m, e_h, e_m = map(int, m.groups())
    if (s_h * 60 + s_m) >= (e_h * 60 + e_m):
        return None
    return f"{s_h:02d}:{s_m:02d}", f"{e_h:02d}:{e_m:02d}"


@router.callback_query(ScheduleCB.filter(F.action == "menu"))
async def cb_schedule_menu(callback: CallbackQuery, state: FSMContext, repo: CRMRepository) -> None:
    await state.clear()
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    hours = await repo.get_working_hours(master.id)
    await safe_edit_text(
        callback.message,
        "🗓 <b>График работы на неделю</b>\nНажмите на день, чтобы изменить часы, перерыв или сделать его выходным:",
        reply_markup=schedule_menu_kb(hours),
    )
    await callback.answer()


@router.callback_query(ScheduleCB.filter(F.action == "day"))
async def cb_schedule_day(callback: CallbackQuery, callback_data: ScheduleCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    wh = await repo.get_working_day(master.id, callback_data.val)
    if wh is None:
        await callback.answer("День не найден", show_alert=True)
        return
    wd_name = WEEKDAY_NAMES_FULL[wh.weekday]
    status = "Рабочий день" if wh.is_working else "Выходной"
    brk = f"{wh.break_start}–{wh.break_end}" if wh.break_start and wh.break_end else "нет"
    text = (
        f"🗓 <b>{wd_name}</b>\n\n"
        f"📍 Статус: <b>{status}</b>\n"
        f"🕒 Рабочие часы: <b>{wh.start_time}–{wh.end_time}</b>\n"
        f"☕ Перерыв / обед: <b>{brk}</b>"
    )
    await safe_edit_text(callback.message, text, reply_markup=schedule_day_kb(wh))
    await callback.answer()


@router.callback_query(ScheduleCB.filter(F.action == "toggle"))
async def cb_schedule_toggle(callback: CallbackQuery, callback_data: ScheduleCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    wh = await repo.get_working_day(master.id, callback_data.val)
    if wh is None:
        await callback.answer()
        return
    await repo.upsert_working_hours(
        master.id,
        wh.weekday,
        is_working=not wh.is_working,
        start_time=wh.start_time,
        end_time=wh.end_time,
        break_start=wh.break_start,
        break_end=wh.break_end,
    )
    await cb_schedule_day(callback, ScheduleCB(action="day", val=wh.weekday), repo)


@router.callback_query(ScheduleCB.filter(F.action == "brk_clr"))
async def cb_schedule_clear_break(callback: CallbackQuery, callback_data: ScheduleCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    wh = await repo.get_working_day(master.id, callback_data.val)
    if wh:
        await repo.upsert_working_hours(
            master.id,
            wh.weekday,
            is_working=wh.is_working,
            start_time=wh.start_time,
            end_time=wh.end_time,
            break_start=None,
            break_end=None,
        )
    await cb_schedule_day(callback, ScheduleCB(action="day", val=callback_data.val), repo)


@router.callback_query(ScheduleCB.filter(F.action == "hours"))
async def cb_schedule_hours_ask(callback: CallbackQuery, callback_data: ScheduleCB, state: FSMContext) -> None:
    assert callback.message is not None
    await state.update_data(weekday=callback_data.val)
    await state.set_state(ScheduleFormFSM.edit_hours)
    await safe_edit_text(
        callback.message,
        f"🕒 Введите рабочие часы для <b>{WEEKDAY_NAMES_FULL[callback_data.val]}</b> в формате <code>10:00-20:00</code>:",
        reply_markup=cancel_fsm_kb(f"sch:day:{callback_data.val}"),
    )
    await callback.answer()


@router.message(ScheduleFormFSM.edit_hours)
async def msg_schedule_hours_save(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    parsed = _parse_time_range(message.text or "")
    if parsed is None:
        await message.answer("Неверный формат. Укажите интервал вида <code>09:30-19:00</code>:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    weekday = data["weekday"]
    if master:
        wh = await repo.get_working_day(master.id, weekday)
        assert wh is not None
        updated = await repo.upsert_working_hours(
            master.id,
            weekday,
            is_working=True,
            start_time=parsed[0],
            end_time=parsed[1],
            break_start=wh.break_start,
            break_end=wh.break_end,
        )
        await state.clear()
        await message.answer("✅ Рабочие часы обновлены.", reply_markup=schedule_day_kb(updated))


@router.callback_query(ScheduleCB.filter(F.action == "brk"))
async def cb_schedule_break_ask(callback: CallbackQuery, callback_data: ScheduleCB, state: FSMContext) -> None:
    assert callback.message is not None
    await state.update_data(weekday=callback_data.val)
    await state.set_state(ScheduleFormFSM.edit_break)
    await safe_edit_text(
        callback.message,
        f"☕ Введите время перерыва для <b>{WEEKDAY_NAMES_FULL[callback_data.val]}</b> в формате <code>13:00-14:00</code>:",
        reply_markup=cancel_fsm_kb(f"sch:day:{callback_data.val}"),
    )
    await callback.answer()


@router.message(ScheduleFormFSM.edit_break)
async def msg_schedule_break_save(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    parsed = _parse_time_range(message.text or "")
    if parsed is None:
        await message.answer("Неверный формат. Укажите интервал вида <code>13:00-14:00</code>:")
        return
    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    weekday = data["weekday"]
    if master:
        wh = await repo.get_working_day(master.id, weekday)
        assert wh is not None
        updated = await repo.upsert_working_hours(
            master.id,
            weekday,
            is_working=wh.is_working,
            start_time=wh.start_time,
            end_time=wh.end_time,
            break_start=parsed[0],
            break_end=parsed[1],
        )
        await state.clear()
        await message.answer("✅ Перерыв сохранён.", reply_markup=schedule_day_kb(updated))


# ------------------------------------------------------------------
# Blocked Dates / Windows
# ------------------------------------------------------------------


@router.callback_query(ScheduleCB.filter(F.action == "blocks"))
async def cb_blocks_list(callback: CallbackQuery, state: FSMContext, repo: CRMRepository) -> None:
    await state.clear()
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is None:
        await callback.answer()
        return
    blocks = await repo.list_blocked_slots(master.id)
    text = "🚧 <b>Блокировки дат и окон</b>\nНажмите на блокировку, чтобы удалить её, или добавьте новую:"
    await safe_edit_text(callback.message, text, reply_markup=blocked_slots_kb(blocks))
    await callback.answer()


@router.callback_query(ScheduleCB.filter(F.action == "blk_del"))
async def cb_block_delete(callback: CallbackQuery, callback_data: ScheduleCB, repo: CRMRepository) -> None:
    assert callback.from_user is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master:
        await repo.delete_blocked_slot(callback_data.val, master.id)
        blocks = await repo.list_blocked_slots(master.id)
        assert callback.message is not None
        await safe_edit_text(
            callback.message,
            "🚧 <b>Блокировки дат и окон</b>",
            reply_markup=blocked_slots_kb(blocks),
        )
    await callback.answer("Блокировка удалена")


@router.callback_query(ScheduleCB.filter(F.action == "blk_add"))
async def cb_block_add_ask_date(callback: CallbackQuery, state: FSMContext) -> None:
    assert callback.message is not None
    await state.set_state(ScheduleFormFSM.block_date)
    await safe_edit_text(
        callback.message,
        "🚧 Введите дату блокировки в формате <code>ГГГГ-ММ-ДД</code> (например: <code>2026-12-15</code>):",
        reply_markup=cancel_fsm_kb("sch:blocks:0"),
    )
    await callback.answer()


@router.message(ScheduleFormFSM.block_date)
async def msg_block_date(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    try:
        date.fromisoformat(raw)
    except ValueError:
        await message.answer("Неверная дата. Используйте формат <code>ГГГГ-ММ-ДД</code>:")
        return
    await state.update_data(block_date=raw)
    await state.set_state(ScheduleFormFSM.block_range)
    await message.answer(
        "Укажите интервал времени (например <code>14:00-17:00</code>) или отправьте <code>весь день</code>:",
        reply_markup=cancel_fsm_kb("sch:blocks:0"),
    )


@router.message(ScheduleFormFSM.block_range)
async def msg_block_range(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    raw = (message.text or "").strip().lower()
    if raw in ("весь день", "день", "-", "all"):
        start_t, end_t = None, None
    else:
        parsed = _parse_time_range(raw)
        if parsed is None:
            await message.answer("Введите интервал <code>14:00-17:00</code> или слово <code>весь день</code>:")
            return
        start_t, end_t = parsed

    master = await repo.get_master_by_tg_id(message.from_user.id)
    data = await state.get_data()
    if master:
        await repo.add_blocked_slot(
            master.id,
            block_date=data["block_date"],
            start_time=start_t,
            end_time=end_t,
        )
        blocks = await repo.list_blocked_slots(master.id)
        await state.clear()
        await message.answer("✅ Блокировка добавлена.", reply_markup=blocked_slots_kb(blocks))
