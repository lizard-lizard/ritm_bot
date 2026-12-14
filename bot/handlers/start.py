"""Entry commands (/start, /menu, /cancel, /pro) and Master onboarding wizard."""

from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.db.models import NICHE_PRESETS
from bot.db.repository import CRMRepository
from bot.handlers.helpers import render_client_master_card, render_master_dashboard, send_master_link_with_qr
from bot.services.qr_service import parse_booking_start_param
from bot.keyboards.callbacks import NavCB
from bot.keyboards.common_kb import cancel_fsm_kb, onboarding_niche_kb, welcome_kb
from bot.services.freemium import PlanGuard
from bot.services.moderation import check_text, sanitize_text
from bot.services.notifications import esc, safe_edit_text
from bot.states.forms import OnboardingFSM

router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    """Handle /start and deep-links `/start m_<slug>`."""
    await state.clear()
    assert message.from_user is not None
    tg_id = message.from_user.id
    args = (command.args or "").strip()

    if args.startswith("src_"):
        src_tag = re.sub(r"[^a-z0-9_-]+", "", args[4:].strip().lower())[:32]
        if src_tag:
            await state.update_data(acquisition_source=src_tag)

    if args.startswith("m_"):
        slug, service_id = parse_booking_start_param(args)
        master = await repo.get_master_by_slug(slug) if slug else None
        if master is None or master.is_banned or master.is_archived:
            await message.answer(
                "😔 Мастер по этой ссылке не найден.\n"
                "Проверьте ссылку или попросите мастера отправить её ещё раз."
            )
            return
        await repo.get_or_create_client_by_tg(
            master.id,
            tg_user_id=tg_id,
            tg_username=message.from_user.username,
            name=message.from_user.full_name or "Клиент",
        )
        await render_client_master_card(
            message,
            master=master,
            viewer_tg_id=tg_id,
            repo=repo,
            plan_guard=plan_guard,
            settings=settings,
            highlight_service_id=service_id,
        )
        return

    master = await repo.get_master_by_tg_id(tg_id)
    if master is not None:
        await render_master_dashboard(message, master=master, repo=repo, plan_guard=plan_guard, settings=settings)
        return

    client_masters = await repo.list_client_masters(tg_id)
    text = (
        f"👋 <b>Добро пожаловать в Ритм, {esc(message.from_user.first_name or 'друг')}!</b>\n\n"
        "Личное расписание, база клиентов и онлайн-запись прямо в Telegram — без лишних звонков и таблиц.\n\n"
        "• <b>Специалистам:</b> календарь, услуги, напоминания клиентам и своя ссылка на запись\n"
        "• <b>Клиентам:</b> выбор мастера, свободные окна 24/7 и перенос визита в два касания\n\n"
        "Откройте приложение кнопкой ниже или выберите нужное действие:"
    )
    await message.answer(
        text,
        reply_markup=welcome_kb(is_master=False, has_client_history=bool(client_masters), webapp_url=settings.webapp_url),
    )


@router.message(Command("menu"))
async def cmd_menu(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    """Return to master dashboard or welcome screen."""
    await state.clear()
    assert message.from_user is not None
    tg_id = message.from_user.id
    master = await repo.get_master_by_tg_id(tg_id)
    if master is not None:
        await render_master_dashboard(message, master=master, repo=repo, plan_guard=plan_guard, settings=settings)
        return
    client_masters = await repo.list_client_masters(tg_id)
    await message.answer(
        "🏠 Главное меню:",
        reply_markup=welcome_kb(is_master=False, has_client_history=bool(client_masters), webapp_url=settings.webapp_url),
    )


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    """Cancel any active FSM flow."""
    await state.clear()
    assert message.from_user is not None
    master = await repo.get_master_by_tg_id(message.from_user.id)
    if master is not None:
        await message.answer("❌ Действие отменено.")
        await render_master_dashboard(message, master=master, repo=repo, plan_guard=plan_guard, settings=settings)
    else:
        await message.answer("❌ Действие отменено. Нажмите /start, чтобы начать заново.")


@router.callback_query(NavCB.filter(F.action == "home"), StateFilter("*"))
async def cb_home(
    callback: CallbackQuery,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    await state.clear()
    assert callback.from_user is not None
    assert callback.message is not None
    master = await repo.get_master_by_tg_id(callback.from_user.id)
    if master is not None:
        await render_master_dashboard(callback, master=master, repo=repo, plan_guard=plan_guard, settings=settings)
    else:
        client_masters = await repo.list_client_masters(callback.from_user.id)
        await safe_edit_text(
            callback.message,
            "🏠 Выберите режим работы:",
            reply_markup=welcome_kb(is_master=False, has_client_history=bool(client_masters), webapp_url=settings.webapp_url),
        )
    await callback.answer()


# ------------------------------------------------------------------
# Master Onboarding Wizard
# ------------------------------------------------------------------


@router.callback_query(NavCB.filter(F.action == "onboard"))
async def cb_start_onboard(callback: CallbackQuery, state: FSMContext, repo: CRMRepository, plan_guard: PlanGuard) -> None:
    assert callback.from_user is not None
    assert callback.message is not None
    existing = await repo.get_master_by_tg_id(callback.from_user.id)
    if existing is not None:
        await state.clear()
        await render_master_dashboard(callback, master=existing, repo=repo, plan_guard=plan_guard)
        await callback.answer()
        return

    await state.set_state(OnboardingFSM.niche)
    await safe_edit_text(
        callback.message,
        "🚀 <b>Создание CRM за 1 минуту</b>\n\n"
        "Шаг 1 из 3: выберите вашу сферу (мы сразу добавим готовые услуги и график, их можно изменить в любой момент):",
        reply_markup=onboarding_niche_kb(),
    )
    await callback.answer()


@router.callback_query(OnboardingFSM.niche, NavCB.filter(F.action == "onboard_niche"))
async def cb_onboard_niche(callback: CallbackQuery, callback_data: NavCB, state: FSMContext) -> None:
    assert callback.message is not None
    niche = callback_data.extra if callback_data.extra in NICHE_PRESETS else "other"
    await state.update_data(niche=niche)
    await state.set_state(OnboardingFSM.display_name)
    await safe_edit_text(
        callback.message,
        "Шаг 2 из 3: как вас представить клиентам?\n"
        "Например: <i>Анна Иванова</i> или <i>Мария (маникюр)</i>",
        reply_markup=cancel_fsm_kb("nav:home:"),
    )
    await callback.answer()


@router.message(OnboardingFSM.display_name)
async def msg_onboard_name(message: Message, state: FSMContext, repo: CRMRepository) -> None:
    assert message.from_user is not None
    existing = await repo.get_master_by_tg_id(message.from_user.id, include_archived=True)
    if existing is not None and existing.is_banned:
        await state.clear()
        await message.answer(
            f"⛔ Ваш профиль специалиста ограничен модерацией: {esc(existing.ban_reason or 'нарушение правил')}"
        )
        return
    name = sanitize_text(message.text, max_len=60)
    if len(name) < 2 or len(name) > 60:
        await message.answer("Введите имя длиной от 2 до 60 символов:")
        return
    mod = check_text(name, field_label="Имя мастера", allow_links=False)
    if not mod.allowed:
        await repo.log_moderation_event(
            message.from_user.id,
            source="bot_onboard",
            field_name="Имя мастера",
            category=mod.category,
            snippet=mod.matched,
        )
        await message.answer(f"⚠️ {esc(mod.reason)}. Попробуйте ещё раз:")
        return
    data = await state.get_data()
    preset = NICHE_PRESETS.get(data.get("niche", "other"), NICHE_PRESETS["other"])
    await state.update_data(display_name=name)
    await state.set_state(OnboardingFSM.business_title)
    await message.answer(
        f"Шаг 3 из 3: укажите вашу специализацию или название (или отправьте <code>-</code>, "
        f"чтобы оставить «{esc(preset.default_title)}»):",
        reply_markup=cancel_fsm_kb("nav:home:"),
    )


@router.message(OnboardingFSM.business_title)
async def msg_onboard_title(
    message: Message,
    state: FSMContext,
    repo: CRMRepository,
    plan_guard: PlanGuard,
    settings: Settings,
) -> None:
    assert message.from_user is not None
    raw_title = sanitize_text(message.text, max_len=80)
    data = await state.get_data()
    niche = data.get("niche", "other")
    preset = NICHE_PRESETS.get(niche, NICHE_PRESETS["other"])
    title = preset.default_title if raw_title in ("-", "") else raw_title
    if raw_title not in ("-", ""):
        mod = check_text(title, field_label="Специализация", allow_links=False)
        if not mod.allowed:
            await repo.log_moderation_event(
                message.from_user.id,
                source="bot_onboard",
                field_name="Специализация",
                category=mod.category,
                snippet=mod.matched,
            )
            await message.answer(f"⚠️ {esc(mod.reason)}. Введите другую специализацию:")
            return

    master = await repo.create_master(
        tg_user_id=message.from_user.id,
        display_name=data["display_name"],
        business_title=title,
        niche=niche,
        add_starter_services=True,
        acquisition_source=str(data.get("acquisition_source") or ""),
    )
    await state.clear()
    await send_master_link_with_qr(
        message,
        master=master,
        repo=repo,
        settings=settings,
        intro_html=(
            "🎉 <b>CRM готова к работе!</b>\n"
            "Мы добавили стартовые услуги и стандартный график (Пн–Пт 10:00–20:00, Сб 11:00–18:00)."
        ),
        include_back_btn=False,
    )
    await render_master_dashboard(message, master=master, repo=repo, plan_guard=plan_guard, settings=settings)
