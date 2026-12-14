"""QR code generation (SVG/PNG/matrix), deep-link builders, and social copy templates."""

from __future__ import annotations

import html
import io
import re
import segno

from bot.db.models import Master, Service

_LINK_REQUEST_PHRASES = frozenset(
    {
        "ссылка",
        "моя ссылка",
        "ссылку",
        "дай ссылку",
        "скинь ссылку",
        "пришли ссылку",
        "получить ссылку",
        "ссылка для записи",
        "ссылка на запись",
        "ссылка клиентам",
        "qr",
        "qr код",
        "qr-код",
        "мой qr",
        "мой qr код",
        "мой qr-код",
        "кьюар",
        "кьюар код",
        "кьюар-код",
        "link",
        "my link",
    }
)


def is_link_request_text(text: str | None) -> bool:
    """Return True only when user text is an explicit request for their booking link or QR."""
    if not text:
        return False
    normalized = re.sub(r"\s+", " ", text.strip().lower()).strip('.,!?—–-:;()"«»\'')
    if not normalized or len(normalized) > 40:
        return False
    return normalized in _LINK_REQUEST_PHRASES


def parse_booking_start_param(param: str | None) -> tuple[str | None, int | None]:
    """Parse Telegram start / start_param payload like 'm_anna' or 'm_anna__s_12'."""
    if not param:
        return None, None
    cleaned = param.strip()
    if not cleaned.startswith("m_"):
        return None, None
    body = cleaned[2:].strip()
    if not body:
        return None, None
    if "__s_" in body:
        left, right = body.rsplit("__s_", 1)
        if right.isdigit() and int(right) > 0:
            slug = left.strip()
            return (slug or None), int(right)
    return body, None


def build_booking_links(
    slug: str,
    *,
    bot_username: str,
    webapp_url: str,
    service_id: int | None = None,
) -> dict[str, str]:
    """Build Telegram deep-link, WebApp link, and preferred primary URL for a master or service."""
    start_arg = f"m_{slug}__s_{service_id}" if service_id else f"m_{slug}"
    bot_link = f"https://t.me/{bot_username}?start={start_arg}" if bot_username else ""
    base = webapp_url.rstrip("/") if webapp_url else ""
    svc_qs = f"&service_id={service_id}" if service_id else ""
    web_link = f"{base}/?slug={slug}{svc_qs}" if base else f"/?slug={slug}{svc_qs}"
    return {
        "bot": bot_link,
        "webapp": web_link,
        "primary": bot_link or web_link,
    }


def make_qr_matrix(data: str, *, error: str = "h") -> list[str]:
    """Return compact binary matrix rows ('0'/'1') for ISO/IEC 18004 QR code."""
    qr = segno.make(data or "https://t.me", error=error, boost_error=False)
    return ["".join("1" if cell else "0" for cell in row) for row in qr.matrix]


def _in_finder(r: int, c: int, n: int) -> bool:
    return (r < 7 and c < 7) or (r < 7 and c >= n - 7) or (r >= n - 7 and c < 7)


def _finder_eye_svg(x: float, y: float, fg: str, bg: str, rounded: bool) -> str:
    outer_r = "1.5" if rounded else "0"
    mid_r = "0.95" if rounded else "0"
    core_r = "0.6" if rounded else "0"
    return (
        f'<rect x="{x}" y="{y}" width="7" height="7" rx="{outer_r}" fill="{fg}"/>'
        f'<rect x="{x + 1}" y="{y + 1}" width="5" height="5" rx="{mid_r}" fill="{bg}"/>'
        f'<rect x="{x + 2}" y="{y + 2}" width="3" height="3" rx="{core_r}" fill="{fg}"/>'
    )


def render_qr_svg(
    data: str,
    *,
    style: str = "rounded",
    fg: str = "#111113",
    bg: str = "#FFFFFF",
    include_brand: bool = True,
) -> str:
    """Render a scannable, studio-quality SVG QR code with optional center Ritm mark."""
    norm_style = style if style in ("rounded", "classic", "dots") else "rounded"
    matrix = make_qr_matrix(data, error="h" if include_brand else "m")
    n = len(matrix)
    border = 3
    total = n + border * 2

    fg_esc = html.escape(fg, quote=True)
    bg_esc = html.escape(bg, quote=True)

    box = (5 if n <= 29 else (7 if n <= 41 else 9)) if include_brand and n >= 25 else 0
    c0 = (n - box) // 2 if box else -1
    c1 = c0 + box - 1 if box else -1

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="512" height="512" shape-rendering="geometricPrecision" role="img" aria-label="QR code">',
        f'<rect width="{total}" height="{total}" fill="{bg_esc}"/>',
    ]

    rounded_eyes = norm_style != "classic"
    parts.append(_finder_eye_svg(border, border, fg_esc, bg_esc, rounded_eyes))
    parts.append(_finder_eye_svg(border + n - 7, border, fg_esc, bg_esc, rounded_eyes))
    parts.append(_finder_eye_svg(border, border + n - 7, fg_esc, bg_esc, rounded_eyes))

    for r, row in enumerate(matrix):
        y = border + r
        for c, bit in enumerate(row):
            if bit != "1":
                continue
            if _in_finder(r, c, n):
                continue
            if box and c0 <= r <= c1 and c0 <= c <= c1:
                continue
            x = border + c
            if norm_style == "dots":
                parts.append(f'<circle cx="{x + 0.5}" cy="{y + 0.5}" r="0.43" fill="{fg_esc}"/>')
            elif norm_style == "rounded":
                parts.append(
                    f'<rect x="{x + 0.04}" y="{y + 0.04}" width="0.92" height="0.92" rx="0.32" fill="{fg_esc}"/>'
                )
            else:
                parts.append(f'<rect x="{x}" y="{y}" width="1" height="1" fill="{fg_esc}"/>')

    if box:
        bx = border + c0
        by = border + c0
        pad = 0.25
        tx = bx + pad
        ty = by + pad
        tw = box - pad * 2
        # Clean white rounded tile + subtle frame + scaled Ritm pulse polyline
        s = tw / 24.0
        pulse_d = (
            f"M {tx + 4.2 * s:.3f} {ty + 13 * s:.3f} "
            f"h {3.1 * s:.3f} "
            f"l {2.1 * s:.3f} {-5.2 * s:.3f} "
            f"l {3.0 * s:.3f} {8.4 * s:.3f} "
            f"l {2.3 * s:.3f} {-5.4 * s:.3f} "
            f"l {1.7 * s:.3f} {2.2 * s:.3f} "
            f"h {3.4 * s:.3f}"
        )
        parts.append(
            f'<rect x="{bx}" y="{by}" width="{box}" height="{box}" rx="{box * 0.24:.2f}" fill="{bg_esc}"/>'
        )
        parts.append(
            f'<rect x="{tx:.3f}" y="{ty:.3f}" width="{tw:.3f}" height="{tw:.3f}" rx="{tw * 0.26:.3f}" '
            f'fill="{bg_esc}" stroke="{fg_esc}" stroke-opacity="0.16" stroke-width="{max(0.18, box * 0.04):.3f}"/>'
        )
        parts.append(
            f'<path d="{pulse_d}" fill="none" stroke="{fg_esc}" stroke-width="{max(0.45, box * 0.1):.3f}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
        )

    parts.append("</svg>")
    return "".join(parts)


def render_qr_png(
    data: str,
    *,
    scale: int = 12,
    border: int = 4,
    dark: str = "#111113",
    light: str = "#FFFFFF",
) -> bytes:
    """Render high-contrast scannable PNG QR bytes directly via segno."""
    qr = segno.make(data or "https://t.me", error="h", boost_error=False)
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=scale, border=border, dark=dark, light=light)
    return buf.getvalue()


def build_share_templates(
    master: Master,
    *,
    url: str,
    service: Service | None = None,
) -> list[dict[str, str]]:
    """Build ready-to-copy promo and messenger templates for the selected target."""
    if service is not None:
        bio_text = f"Запись на «{service.name}» ({service.price} ₽) онлайн за 30 сек 👇\n{url}"
        reply_text = (
            f"Буду рад(а) видеть вас! Выбрать удобное окошко на «{service.name}» "
            f"({service.duration_min} мин · {service.price} ₽) можно прямо в Telegram: {url}"
        )
        post_text = (
            f"✨ {service.name} — {service.price} ₽\n"
            f"{master.display_name} · {master.business_title}\n\n"
            f"Свободные даты и время уже открыты для онлайн-записи без звонков:\n👉 {url}"
        )
    else:
        bio_text = f"Онлайн-запись на удобное время в Telegram 👇\n{url}"
        reply_text = (
            f"Чтобы выбрать услугу и удобное окошко, перейдите по моей ссылке для записи в Telegram — "
            f"это займёт меньше минуты: {url}"
        )
        post_text = (
            f"📅 Открыта онлайн-запись ({master.business_title})\n"
            f"Выбирайте услугу, дату и точное время 24/7 прямо в Telegram — без переписок и ожидания:\n👉 {url}"
        )

    return [
        {
            "id": "bio",
            "title": "Шапка профиля (Instagram / Telegram / VK)",
            "hint": "Короткий призыв + прямая ссылка",
            "text": bio_text,
        },
        {
            "id": "reply",
            "title": "Ответ клиенту в переписке",
            "hint": "Удобно отправить в личные сообщения",
            "text": reply_text,
        },
        {
            "id": "post",
            "title": "Пост или сторис",
            "hint": "Описание записи для ленты и канала",
            "text": post_text,
        },
    ]
