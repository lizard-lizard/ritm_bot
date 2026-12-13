"""Idempotent demo data seeder for local Mini App browser preview."""

from __future__ import annotations

from datetime import timedelta

from bot.db.models import Master
from bot.db.repository import CRMRepository, utc_now
from bot.services.freemium import PlanGuard
from bot.services.slots import get_zone, local_to_utc
from bot.web.auth import DEMO_CLIENT_TG_ID, DEMO_MASTER_TG_ID


async def _seed_extra_specialists(repo: CRMRepository) -> None:
    """Idempotently seed additional specialists across niches for client search."""
    specs = [
        {
            "tg_user_id": 100002,
            "slug": "elena_brows",
            "display_name": "Елена Морозова",
            "business_title": "Бровист и ламимейкер",
            "niche": "beauty",
            "bio": "Архитектура бровей и ламинирование ресниц. Принимаю у м. Белорусская.",
            "services": [
                ("Коррекция и окрашивание бровей", 60, 1400, "Подбор формы, окрашивание краской или хной."),
                ("Долговременная укладка бровей", 75, 2000, "Укладка, коррекция, окрашивание и уход."),
                ("Ламинирование ресниц", 75, 2200, "Естественный изгиб, окрашивание и ботокс."),
            ],
        },
        {
            "tg_user_id": 100003,
            "slug": "dmitry_math",
            "display_name": "Дмитрий Волков",
            "business_title": "Репетитор по математике и ЕГЭ",
            "niche": "tutor",
            "bio": "Готовлю к ЕГЭ (профиль/база) и ОГЭ. 8 лет стажа, средний балл учеников 84+.",
            "services": [
                ("Диагностическое занятие", 45, 900, "Проверка знаний и индивидуальный план подготовки."),
                ("Подготовка к ЕГЭ (профиль)", 60, 1800, "Разбор 1-й и 2-й части, домашка с проверкой."),
                ("Занятие 90 минут (ЕГЭ / ОГЭ)", 90, 2500, "Углублённая практика по сложным задачам."),
            ],
        },
        {
            "tg_user_id": 100004,
            "slug": "sophia_eng",
            "display_name": "Софья Лебедева",
            "business_title": "Репетитор по английскому языку",
            "niche": "tutor",
            "bio": "Разговорный английский для взрослых и подготовка к ЕГЭ/IELTS онлайн.",
            "services": [
                ("Пробный урок английского", 45, 700, "Определение уровня (A1–C1) и подбор материалов."),
                ("Разговорный английский (60 мин)", 60, 1600, "Преодоление языкового барьера и лексика."),
                ("Подготовка к ЕГЭ / IELTS", 90, 2300, "Эссе, аудирование, устная часть по формату."),
            ],
        },
        {
            "tg_user_id": 100005,
            "slug": "maxim_massage",
            "display_name": "Максим Орлов",
            "business_title": "Специалист по массажу",
            "niche": "other",
            "bio": "Классический, спортивный и расслабляющий массаж спины и шейно-воротниковой зоны.",
            "services": [
                ("Массаж спины и шеи", 45, 1900, "Снятие зажимов и усталости после работы за компьютером."),
                ("Общий классический массаж", 90, 3200, "Полная проработка всех групп мышц."),
            ],
        },
    ]

    for spec in specs:
        if await repo.get_master_by_slug(spec["slug"]) is not None:
            continue
        m = await repo.create_master(
            tg_user_id=spec["tg_user_id"],
            display_name=spec["display_name"],
            business_title=spec["business_title"],
            niche=spec["niche"],
            bio=spec["bio"],
            timezone_name="Europe/Moscow",
            add_starter_services=False,
        )
        await repo.conn.execute("UPDATE masters SET slug = ? WHERE id = ?", (spec["slug"], m.id))
        await repo.conn.commit()
        for name, dur, price, desc in spec["services"]:
            await repo.create_service(m.id, name=name, duration_min=dur, price=price, description=desc)


async def _seed_demo_reviews(repo: CRMRepository) -> None:
    """Idempotently seed verified reviews on completed demo appointments."""
    now_dt = utc_now()
    anna = await repo.get_master_by_slug("anna_nails")
    if anna is not None:
        _, rev_cnt = await repo.get_master_rating_summary(anna.id)
        if rev_cnt == 0:
            completed = await repo.list_master_appointments(anna.id, statuses=("completed",), descending=True, limit=5)
            # Leave Maria's latest completed appointment unreviewed so she can also test leaving a review!
            c2_appts = [d for d in completed if d.client_tg_user_id != DEMO_CLIENT_TG_ID]
            sample_reviews = [
                (5, "Очень аккуратный маникюр, покрытие держится идеально уже 3 недели."),
                (5, "Уютно и стерильно, френч получился ровно таким, как хотела."),
            ]
            for idx, detail in enumerate(c2_appts[:2]):
                rating, comment = sample_reviews[idx]
                try:
                    await repo.create_review(
                        master_id=anna.id,
                        client_id=detail.appointment.client_id,
                        appointment_id=detail.appointment.id,
                        rating=rating,
                        comment=comment,
                    )
                except Exception:
                    pass

    # Seed 1 completed appointment + review for tutors so search sorting by rating shines
    tutor_reviews = [
        ("dmitry_math", "Игорь", 5, "Объясняет сложные задачи простым языком, подняли пробник на 20 баллов."),
        ("sophia_eng", "Полина", 5, "Отличная практика разговорного английского без скучной зубрёжки."),
    ]
    for slug, cli_name, rating, comment in tutor_reviews:
        tm = await repo.get_master_by_slug(slug)
        if tm is None:
            continue
        _, rev_cnt = await repo.get_master_rating_summary(tm.id)
        if rev_cnt > 0:
            continue
        svcs = await repo.list_services(tm.id, active_only=True)
        if not svcs:
            continue
        svc = svcs[0]
        cli = await repo.create_offline_client(tm.id, name=cli_name)
        st = local_to_utc(now_dt.astimezone(get_zone(tm.timezone)).date() - timedelta(days=4), "15:00", tm.timezone)
        appt = await repo.create_appointment(
            master_id=tm.id,
            client_id=cli.id,
            service_id=svc.id,
            service_name=svc.name,
            price=svc.price,
            duration_min=svc.duration_min,
            start_utc=st,
            end_utc=st + timedelta(minutes=svc.duration_min),
            status="confirmed",
        )
        await repo.complete_and_pay_appointment(appt.id, payment_method="transfer", paid_amount=svc.price)
        await repo.create_review(
            master_id=tm.id,
            client_id=cli.id,
            appointment_id=appt.id,
            rating=rating,
            comment=comment,
        )


async def seed_demo_data(repo: CRMRepository, plan_guard: PlanGuard) -> Master:
    """Populate realistic Russian demo studio data if the demo master does not exist yet."""
    existing = await repo.get_master_by_slug("anna_nails")
    if existing is not None:
        await _seed_extra_specialists(repo)
        await _seed_demo_reviews(repo)
        return existing

    master = await repo.create_master(
        tg_user_id=DEMO_MASTER_TG_ID,
        display_name="Анна Соколова",
        business_title="Мастер маникюра на дому",
        niche="beauty",
        bio="Уютная студия в 5 минутах от м. Сокол. Стерилизация по СанПиН, чай и плед.",
        timezone_name="Europe/Moscow",
        add_starter_services=False,
    )
    # Set deterministic clean slug for demo
    await repo.conn.execute("UPDATE masters SET slug = ? WHERE id = ?", ("anna_nails", master.id))
    await repo.conn.commit()
    master = await repo.get_master_by_id(master.id)
    assert master is not None

    # Services (4 of 5 Free limit so master can try adding 1 more and hit limit on 6th)
    s1 = await repo.create_service(
        master.id,
        name="Маникюр + гель-лак",
        duration_min=120,
        price=2200,
        description="Снятие, комбинированный маникюр, выравнивание и стойкое покрытие.",
    )
    s2 = await repo.create_service(
        master.id,
        name="Френч / дизайн ногтей",
        duration_min=150,
        price=2700,
        description="Идеальная линия улыбки или минималистичный дизайн на всех ногтях.",
    )
    s3 = await repo.create_service(
        master.id,
        name="Укрепление гелем + покрытие",
        duration_min=120,
        price=2500,
        description="Для тонких и ломких ногтей, носибельность от 3 недель.",
    )
    s4 = await repo.create_service(
        master.id,
        name="Комби-маникюр без покрытия",
        duration_min=60,
        price=1100,
        description="Аккуратная обработка кутикулы, форма и питательное масло.",
    )

    # Clients
    c1, _ = await repo.get_or_create_client_by_tg(
        master.id,
        tg_user_id=DEMO_CLIENT_TG_ID,
        tg_username="maria_client",
        name="Мария Петрова",
        phone="+7 916 555-12-34",
    )
    await repo.update_client_notes(c1.id, master.id, "Предпочитает молочный нюд Luxio, форма мягкий квадрат.")
    await repo.update_client_tags(c1.id, master.id, "VIP, Постоянный")

    c2 = await repo.create_offline_client(
        master.id,
        name="Екатерина Смирнова",
        phone="+7 926 301-44-89",
        notes="Аллергия на резкий запах праймера, используем бескислотный.",
    )
    await repo.update_client_tags(c2.id, master.id, "VIP")

    c3, _ = await repo.get_or_create_client_by_tg(
        master.id,
        tg_user_id=200002,
        tg_username="alina_k",
        name="Алина Кузнецова",
        phone="+7 903 778-90-12",
    )
    c4 = await repo.create_offline_client(
        master.id,
        name="Дарья Волкова",
        phone="+7 985 112-33-40",
        notes="Любит винные оттенки осенью и зимой.",
    )

    now_dt = utc_now()
    local_today = now_dt.astimezone(get_zone(master.timezone)).date()

    # Past completed visits (last 14 days) for realistic analytics chart
    past_specs = [
        (local_today - timedelta(days=12), "11:00", c1, s1, "card", 2200),
        (local_today - timedelta(days=9), "14:00", c2, s2, "transfer", 2700),
        (local_today - timedelta(days=6), "12:00", c3, s3, "cash", 2500),
        (local_today - timedelta(days=3), "16:00", c1, s4, "card", 1100),
        (local_today - timedelta(days=1), "13:00", c2, s1, "transfer", 2200),
        # Sleeping client >35 days ago
        (local_today - timedelta(days=36), "15:00", c4, s1, "cash", 2200),
    ]
    for d, hhmm, cli, svc, method, paid in past_specs:
        st = local_to_utc(d, hhmm, master.timezone)
        appt = await repo.create_appointment(
            master_id=master.id,
            client_id=cli.id,
            service_id=svc.id,
            service_name=svc.name,
            price=svc.price,
            duration_min=svc.duration_min,
            start_utc=st,
            end_utc=st + timedelta(minutes=svc.duration_min),
            status="confirmed",
        )
        await repo.complete_and_pay_appointment(appt.id, payment_method=method, paid_amount=paid)

    # Today's & tomorrow's bookings
    today_st1 = local_to_utc(local_today, "11:00", master.timezone)
    await repo.create_appointment(
        master_id=master.id,
        client_id=c1.id,
        service_id=s1.id,
        service_name=s1.name,
        price=s1.price,
        duration_min=s1.duration_min,
        start_utc=today_st1,
        end_utc=today_st1 + timedelta(minutes=s1.duration_min),
        status="confirmed",
        client_comment="Сделаем нежный френч или молочный?",
    )

    today_st2 = local_to_utc(local_today, "15:30", master.timezone)
    await repo.create_appointment(
        master_id=master.id,
        client_id=c3.id,
        service_id=s2.id,
        service_name=s2.name,
        price=s2.price,
        duration_min=s2.duration_min,
        start_utc=today_st2,
        end_utc=today_st2 + timedelta(minutes=s2.duration_min),
        status="pending",
        client_comment="Первое посещение, подскажите домофон пожалуйста.",
    )

    tomorrow_st = local_to_utc(local_today + timedelta(days=1), "12:00", master.timezone)
    await repo.create_appointment(
        master_id=master.id,
        client_id=c2.id,
        service_id=s3.id,
        service_name=s3.name,
        price=s3.price,
        duration_min=s3.duration_min,
        start_utc=tomorrow_st,
        end_utc=tomorrow_st + timedelta(minutes=s3.duration_min),
        status="confirmed",
    )

    await _seed_extra_specialists(repo)
    await _seed_demo_reviews(repo)
    return master
