"""Compact CallbackData schemas (all serialized payloads <= 64 bytes)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class NavCB(CallbackData, prefix="nav"):
    action: str  # home, master, client, onboard, settings, link, switch_client
    extra: str = ""


class ServiceCB(CallbackData, prefix="svc"):
    action: str  # list, view, add, toggle, del, edit_n, edit_p, edit_d
    id: int = 0


class ScheduleCB(CallbackData, prefix="sch"):
    action: str  # menu, day, toggle, hours, brk, brk_clr, blocks, blk_add, blk_del
    val: int = 0


class BookingCB(CallbackData, prefix="bk"):
    action: str  # list, view, ok, can, noshow, pay_menu, pay, note, man_start, man_cli, man_svc, man_dt, man_tm
    id: int = 0
    arg: str = ""


class ClientCB(CallbackData, prefix="cl"):
    action: str  # list, view, add, search, note, tags, edit_p, hist, book
    id: int = 0
    arg: str = ""  # filter or page


class AnalyticsCB(CallbackData, prefix="an"):
    action: str  # view, csv_bk, csv_cl
    days: int = 30  # 0 means all time


class ProCB(CallbackData, prefix="pro"):
    action: str  # menu, trial, stars, rub, promo


class BroadcastCB(CallbackData, prefix="bc"):
    action: str  # menu, seg, send, cancel
    seg: str = ""  # all, vip, sleeping


class ClientFlowCB(CallbackData, prefix="cf"):
    action: str  # card, svc, dt, tm, go, my, view, can, resch, rebook, masters
    m_id: int = 0
    s_id: int = 0
    arg: str = ""  # compact YYYYMMDD or HHMM or booking_id
