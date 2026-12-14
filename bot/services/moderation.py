"""Content censorship, anti-obfuscation normalization, spam/link checks, and slug moderation."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

@dataclass(frozen=True, slots=True)
class ModerationResult:
    """Outcome of checking user-provided text or slug."""

    allowed: bool
    category: str = ""
    reason: str = ""
    field: str = ""
    matched: str = ""


CATEGORY_LABELS: dict[str, str] = {
    "profanity": "Мат или оскорбления",
    "adult_illegal": "Запрещённый контент (18+ / нелегальное / мошенничество)",
    "spam_links": "Реклама, ссылки или @упоминания",
    "spam_flood": "Спам-повторы или КАПС",
    "reserved_slug": "Зарезервированный или недопустимый адрес",
    "admin_ban": "Блокировка администратором",
    "admin_unban": "Разблокировка администратором",
    "review_deleted": "Удаление отзыва",
    "report_resolved": "Жалоба обработана",
    "report_dismissed": "Жалоба отклонена",
}

REPORT_REASONS: dict[str, str] = {
    "profanity": "Мат или оскорбления",
    "spam": "Спам или реклама",
    "fraud": "Мошенничество / обман",
    "adult": "Запрещённый контент (18+)",
    "other": "Другое нарушение",
}

# Homoglyphs + leetspeak -> Cyrillic for Russian anti-obfuscation checks
_TO_CYRILLIC = str.maketrans(
    {
        "a": "а",
        "b": "в",
        "c": "с",
        "e": "е",
        "h": "н",
        "k": "к",
        "m": "м",
        "o": "о",
        "p": "р",
        "t": "т",
        "u": "у",
        "x": "х",
        "y": "у",
        "0": "о",
        "1": "и",
        "3": "е",
        "4": "ч",
        "6": "б",
        "@": "а",
        "$": "с",
        "ё": "е",
    }
)

# Leetspeak -> Latin for English obscenity checks
_TO_LATIN = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "5": "s",
        "@": "a",
        "$": "s",
    }
)

# Invisible spoofing chars (zero-width, bidi overrides, BOM, soft hyphen)
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]+")
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_TOKEN_SPLIT_RE = re.compile(r"[\s,;:|/\\()\[\]{}<>!?\"«»„“—–]+")
_NON_WORD_CYR_RE = re.compile(r"[^а-я0-9]+")
_NON_WORD_LAT_RE = re.compile(r"[^a-z]+")
_REPEAT_COLLAPSE_RE = re.compile(r"(.)\1{2,}")
_REPEAT_SINGLE_RE = re.compile(r"(.)\1+")
_SPACED_FRAG_RE = re.compile(r"(?:^|\s)((?:[а-яa-z0-9*._-]{1,2}(?:[\s*._-]+|$)){3,})", re.IGNORECASE)
_FLOOD_RE = re.compile(r"(.)\1{8,}")

# Protected Russian roots/words (checked BEFORE profanity regexes to avoid Scunthorpe false positives)
_SAFE_CYRILLIC_PREFIXES: tuple[str, ...] = (
    "педикюр",
    "педиатр",
    "эпидерм",
    "эпиляц",
    "депиляц",
    "похуд",
    "худе",
    "худож",
    "худи",
    "хутор",
    "хурм",
    "хунт",
    "расслабл",
    "ослабл",
    "углубл",
    "употребл",
    "оскорбл",
    "истребл",
    "выруб",
    "прибавл",
    "рубит",
    "рубл",
    "ребен",
    "учебн",
    "хлеб",
    "мебел",
    "стебел",
    "колебан",
    "небес",
    "тебе",
    "себе",
    "гребл",
    "гребеш",
    "дебют",
    "дебат",
    "команд",
    "мандарин",
    "страхов",
    "скипидар",
    "сабл",
    "вобл",
    "таблет",
    "ансамбл",
    "публик",
    "республик",
    "сукно",
    "сукон",
    "суккулент",
    "шлюз",
    "блеск",
    "блест",
    "близ",
    "блок",
    "блог",
)

# Inline symbol-masked obscenities (e.g. х*й, п@зда, б*ять, е#ать)
_MASKED_PROFANITY_RE = re.compile(
    r"(?:^|[\s,;:.!?])("
    r"[хx][*#@$%_.\-]+[йеяиюy]|"
    r"[пp][*#@$%_.\-]+[з3][дd]|"
    r"[бb6][*#@$%_.\-]+[яa@][тtдd]?|"
    r"[еe3][*#@$%_.\-]+[аa@][тtлl]|"
    r"[мm][*#@$%_.\-]+[дd][аa@и1][кk]"
    r")(?:$|[\s,;:.!?])",
    re.IGNORECASE,
)

# Russian profanity patterns applied per normalized Cyrillic token
_RU_PROFANITY_RE = re.compile(
    r"(?:"
    r"ху[йеяию]|охуе|нахуй|похуй|"
    r"пизд|"
    r"(?:^|по|за|вы|на|у|разъ?|отъ?|съ?|до|пере|долбо|осто|про|при|объ?)[е]б(?:а|л|н|у|ы|и|о|ш|т|$)|"
    r"(?:^|вы)бля(?:д|т|х|$)|"
    r"муда[кч]|мудил|мудозвон|"
    r"г[ао]ндон|"
    r"шлюх|шалав|"
    r"пид[оае]р|"
    r"^педик(?!юр|ат)|"
    r"^сук[аиуой]|^сучк|"
    r"залуп|дроч|ублюд|мраз[ьи]|чмошн"
    r")"
)

_EN_PROFANITY_RE = re.compile(
    r"^(?:"
    r"fuck\w*|motherfuck\w*|bitch\w*|cunt\w*|whore\w*|slut\w*|"
    r"nigger\w*|faggot\w*|asshole\w*|dickhead\w*|cocksuck\w*|"
    r"pornhub|blowjob\w*"
    r")$"
)

# 18+, escort, drugs, scam/gambling, extremism & hate speech
_ADULT_ILLEGAL_RE = re.compile(
    r"(?:"
    r"\bинтим\w*|"
    r"\bэскорт\w*|"
    r"\bпроститут\w*|"
    r"\bминет\w*|"
    r"секс[\s\-]?услуг\w*|"
    r"\bпорно\w*|"
    r"\bвебкам\w*|\bwebcam\b|\bonlyfans\b|\bонлифанс\w*|"
    r"эротическ\w*\s+массаж\w*|\bэромассаж\w*|"
    r"\bиндивидуалк\w*|"
    r"досуг\s*18\+|"
    r"\bзакладк\w*|"
    r"\bмефедрон\w*|\bмеф\b|\bамфетамин\w*|\bкокаин\w*|\bгероин\w*|"
    r"\bгашиш\w*|\bмарихуан\w*|\bнаркотик\w*|\bпсихотроп\w*|"
    r"онлайн[\s\-]?казино|"
    r"договорн\w*\s+матч\w*|"
    r"раскрутк\w*\s+сч[её]т\w*|"
    r"\bобнал\w*|\bкардинг\w*|"
    r"поддельн\w*\s+документ\w*|"
    r"\bтеракт\w*|\bтеррориз\w*|\bсуицид\w*|"
    r"\bфашиз\w*|\bнациз\w*|\bсвастик\w*|"
    r"\bчурк[аиуео]\b|\bжид[ыаоу]?\b|\bниггер\w*"
    r")",
    re.IGNORECASE,
)

# Disallowed links/mentions when allow_links=False
_STRICT_LINK_RE = re.compile(
    r"(?:"
    r"https?://|"
    r"\bwww\.|"
    r"\bt\.me/|"
    r"\b(?:bit\.ly|clck\.ru|tinyurl\.com|cutt\.ly)/?|"
    r"\b[a-z0-9\-]{2,}\.(?:ru|com|net|org|xyz|top|shop|club|cc|me|io|su|info|biz|vip|bet)\b|"
    r"(?:^|\s)@[a-z0-9_]{3,}"
    r")",
    re.IGNORECASE,
)

# Always block sneaky URL shorteners and Telegram invite spam even in bio/broadcast
_SUSPICIOUS_LINK_RE = re.compile(
    r"(?:"
    r"\b(?:bit\.ly|tinyurl\.com|clck\.ru|cutt\.ly)/|"
    r"\bt\.me/(?:\+|joinchat/)"
    r")",
    re.IGNORECASE,
)

_RESERVED_SLUGS: frozenset[str] = frozenset(
    {
        "admin",
        "administrator",
        "root",
        "support",
        "help",
        "ritm",
        "ritm_bot",
        "ritm_crm",
        "ritm_crmbot",
        "official",
        "moderator",
        "mod",
        "staff",
        "system",
        "api",
        "static",
        "health",
        "login",
        "auth",
        "billing",
        "pro",
        "telegram",
        "botfather",
        "owner",
        "security",
        "report",
        "ban",
    }
)

_BANNED_SLUG_SUBSTRINGS: tuple[str, ...] = (
    "xuy",
    "hui",
    "huy",
    "pizd",
    "blyat",
    "blyad",
    "ebat",
    "eban",
    "porno",
    "porn",
    "escort",
    "fuck",
    "bitch",
    "cunt",
    "whore",
    "slut",
    "scam",
    "casino",
    "drugs",
    "pidor",
    "pidar",
    "suka",
    "mudak",
    "shlyuh",
    "shluh",
    "zalup",
    "droch",
)

_BANNED_SLUG_TOKENS: frozenset[str] = frozenset({"sex", "mef", "ass", "xxx"})


def sanitize_text(text: str | None, *, max_len: int = 500, multiline: bool = False) -> str:
    """Normalize Unicode NFC, strip invisible/zalgo spoofing chars, collapse spacing, and truncate."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFC", str(text))
    cleaned = _INVISIBLE_RE.sub("", cleaned)
    out_chars: list[str] = []
    for ch in cleaned:
        cat = unicodedata.category(ch)
        if cat == "Mn":
            # Drop stray combining marks (zalgo) — legitimate й/ё are already composed in NFC
            continue
        if cat == "Cc" and ch not in ("\n", "\r", "\t"):
            continue
        out_chars.append(ch)
    cleaned = "".join(out_chars).replace("\r\n", "\n").replace("\r", "\n")
    if multiline:
        lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
        cleaned = _MULTI_NL_RE.sub("\n\n", "\n".join(lines)).strip()
    else:
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned.replace("\n", " ").replace("\t", " ")).strip()
    return cleaned[:max_len]


def _normalize_cyr_token(token: str) -> str:
    t = token.lower().translate(_TO_CYRILLIC)
    return _NON_WORD_CYR_RE.sub("", t)


def _normalize_lat_token(token: str) -> str:
    t = token.lower().translate(_TO_LATIN)
    return _NON_WORD_LAT_RE.sub("", t)


def _is_safe_cyr_word(word: str) -> bool:
    if not word:
        return True
    return any(word.startswith(prefix) for prefix in _SAFE_CYRILLIC_PREFIXES)


def _check_cyr_candidate(candidate: str) -> str | None:
    if not candidate or len(candidate) < 3:
        return None
    if _is_safe_cyr_word(candidate):
        return None
    collapsed = _REPEAT_COLLAPSE_RE.sub(r"\1", candidate)
    if _is_safe_cyr_word(collapsed):
        return None
    single = _REPEAT_SINGLE_RE.sub(r"\1", candidate)
    if _is_safe_cyr_word(single):
        return None
    for variant in (candidate, collapsed, single):
        if _RU_PROFANITY_RE.search(variant):
            return candidate[:32]
    return None


def _check_lat_candidate(candidate: str) -> str | None:
    if not candidate or len(candidate) < 3:
        return None
    collapsed = _REPEAT_COLLAPSE_RE.sub(r"\1", candidate)
    for variant in (candidate, collapsed):
        if _EN_PROFANITY_RE.match(variant):
            return candidate[:32]
    return None


def _is_excessive_caps(text: str) -> bool:
    alpha = [ch for ch in text if ch.isalpha()]
    if len(alpha) <= 30:
        return False
    upper = sum(1 for ch in alpha if ch.isupper())
    return (upper / len(alpha)) >= 0.88


def _snippet(text: str, max_len: int = 120) -> str:
    s = text.strip().replace("\n", " ")
    return s[:max_len]


def check_text(
    text: str | None,
    *,
    field_label: str = "Текст",
    allow_links: bool = False,
) -> ModerationResult:
    """Validate text against profanity, illegal/adult content, spam links, and flooding."""
    cleaned = sanitize_text(text, max_len=2000, multiline=True)
    if not cleaned:
        return ModerationResult(allowed=True)

    # 1. Flooding / shouting checks
    if _FLOOD_RE.search(cleaned) or _is_excessive_caps(cleaned):
        return ModerationResult(
            allowed=False,
            category="spam_flood",
            reason=f"Поле «{field_label}» содержит слишком много повторяющихся символов или КАПС",
            field=field_label,
            matched=_snippet(cleaned),
        )

    # 2. Inline masked obscenities (х*й, п@зда, etc.)
    masked_match = _MASKED_PROFANITY_RE.search(cleaned)
    if masked_match:
        return ModerationResult(
            allowed=False,
            category="profanity",
            reason=f"Поле «{field_label}» содержит нецензурную лексику или оскорбления",
            field=field_label,
            matched=masked_match.group(1)[:32],
        )

    # 3. Adult / escort / drugs / gambling / extremism / hate phrases
    adult_match = _ADULT_ILLEGAL_RE.search(cleaned.lower().replace("ё", "е"))
    if adult_match:
        return ModerationResult(
            allowed=False,
            category="adult_illegal",
            reason=f"Поле «{field_label}» содержит запрещённый контент (18+, спам-схемы или нелегальные услуги)",
            field=field_label,
            matched=adult_match.group(0)[:32],
        )

    # 4. Token-level Cyrillic & English profanity check (with homoglyph/leet normalization + whitelist)
    for raw_tok in _TOKEN_SPLIT_RE.split(cleaned):
        if not raw_tok:
            continue
        cyr = _normalize_cyr_token(raw_tok)
        hit = _check_cyr_candidate(cyr)
        if hit:
            return ModerationResult(
                allowed=False,
                category="profanity",
                reason=f"Поле «{field_label}» содержит нецензурную лексику или оскорбления",
                field=field_label,
                matched=hit,
            )
        lat = _normalize_lat_token(raw_tok)
        lat_hit = _check_lat_candidate(lat)
        if lat_hit:
            return ModerationResult(
                allowed=False,
                category="profanity",
                reason=f"Поле «{field_label}» содержит нецензурную лексику или оскорбления",
                field=field_label,
                matched=lat_hit,
            )

    # 5. Spaced-letter evasion detection (ONLY isolated sequences of 1–2 char fragments)
    for frag_match in _SPACED_FRAG_RE.finditer(cleaned.lower()):
        joined_raw = frag_match.group(1)
        hit = _check_cyr_candidate(_normalize_cyr_token(joined_raw))
        if not hit:
            hit = _check_lat_candidate(_normalize_lat_token(joined_raw))
        if hit:
            return ModerationResult(
                allowed=False,
                category="profanity",
                reason=f"Поле «{field_label}» содержит замаскированную нецензурную лексику",
                field=field_label,
                matched=hit,
            )

    # 6. Link / mention spam rules
    if allow_links:
        if _SUSPICIOUS_LINK_RE.search(cleaned):
            return ModerationResult(
                allowed=False,
                category="spam_links",
                reason=f"В поле «{field_label}» запрещены сокращённые ссылки и инвайт-ссылки",
                field=field_label,
                matched=_snippet(cleaned),
            )
    else:
        link_match = _STRICT_LINK_RE.search(cleaned)
        if link_match:
            return ModerationResult(
                allowed=False,
                category="spam_links",
                reason=f"В поле «{field_label}» нельзя указывать ссылки, домены или @упоминания",
                field=field_label,
                matched=link_match.group(0)[:48],
            )

    return ModerationResult(allowed=True)


def check_fields(fields: list[tuple[str, str | None, bool]]) -> ModerationResult:
    """Validate multiple (field_label, value, allow_links) tuples and return first violation."""
    for label, value, allow_links in fields:
        if not value:
            continue
        res = check_text(value, field_label=label, allow_links=allow_links)
        if not res.allowed:
            return res
    return ModerationResult(allowed=True)


def check_slug_moderation(raw_slug: str) -> ModerationResult:
    """Reject reserved platform slugs and obscene/scam words in custom booking URLs."""
    slug = (raw_slug or "").strip().lower()
    if slug in _RESERVED_SLUGS:
        return ModerationResult(
            allowed=False,
            category="reserved_slug",
            reason="Этот адрес зарезервирован системой — выберите другой",
            field="slug",
            matched=slug,
        )

    compact = slug.replace("_", "").replace("-", "")
    for bad in _BANNED_SLUG_SUBSTRINGS:
        if bad in compact:
            return ModerationResult(
                allowed=False,
                category="reserved_slug",
                reason="Короткий адрес содержит недопустимое слово — выберите другой",
                field="slug",
                matched=slug[:32],
            )

    tokens = [t for t in re.split(r"[_-]+", slug) if t]
    for tok in tokens:
        if tok in _BANNED_SLUG_TOKENS:
            return ModerationResult(
                allowed=False,
                category="reserved_slug",
                reason="Короткий адрес содержит недопустимое слово — выберите другой",
                field="slug",
                matched=slug[:32],
            )
    return ModerationResult(allowed=True)
