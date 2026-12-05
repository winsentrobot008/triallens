"""Preset reviewer personas shared by the API, engine prompt and front-end."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Persona:
    id: str
    name_en: str
    name_zh: str
    tagline_en: str
    tagline_zh: str
    description_en: str
    description_zh: str
    browser: dict[str, object]
    max_pages: int
    patience_seconds: float

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": {"en": self.name_en, "zh": self.name_zh},
            "tagline": {"en": self.tagline_en, "zh": self.tagline_zh},
            "description": {"en": self.description_en, "zh": self.description_zh},
            "maxPages": self.max_pages,
            "patienceSeconds": self.patience_seconds,
        }


PERSONAS: dict[str, Persona] = {
    "impatient-newbie": Persona(
        id="impatient-newbie",
        name_en="Impatient first-timer",
        name_zh="急性子新手",
        tagline_en="Judges the first screen in five seconds.",
        tagline_zh="五秒内决定要不要继续看。",
        description_en=(
            "A first-time visitor with no context. Cares about whether the offer, the "
            "next step and the outcome are obvious immediately, and loses patience while waiting."
        ),
        description_zh=(
            "第一次打开你网站的普通用户。只关心：这是什么、下一步点哪里、能得到什么。"
            "加载慢或文案绕就会直接离开。"
        ),
        browser={"viewport": {"width": 1280, "height": 800}, "isMobile": False},
        max_pages=4,
        patience_seconds=5.0,
    ),
    "visual-critic": Persona(
        id="visual-critic",
        name_en="Visual perfectionist",
        name_zh="视觉挑剔党",
        tagline_en="Spots template smell, overflow and broken rhythm.",
        tagline_zh="一眼看出模板感、错位和排版毛病。",
        description_en=(
            "A design-literate visitor who compares the page with polished SaaS products. "
            "Notices cramped text, misaligned grids, missing images, inconsistent spacing and stock-template vibes."
        ),
        description_zh=(
            "看过大量优秀 SaaS 的设计敏感用户。会挑排版拥挤、图文错位、图片缺失、"
            "间距不一致、像免费模板等问题。"
        ),
        browser={"viewport": {"width": 1440, "height": 900}, "isMobile": False},
        max_pages=5,
        patience_seconds=8.0,
    ),
    "paid-buyer": Persona(
        id="paid-buyer",
        name_en="Value-checking buyer",
        name_zh="精算付费买家",
        tagline_en="Decides whether the price page earns trust.",
        tagline_zh="专看价格页值不值得掏钱。",
        description_en=(
            "A visitor who is willing to pay but needs proof. Cares about clear pricing, "
            "what is included, refund terms, trust signals and how many clicks it takes to buy."
        ),
        description_zh=(
            "愿意付费但需要理由的买家。关注价格是否清楚、包含什么、能否退款、"
            "有没有信任背书，以及下单前要犹豫几次。"
        ),
        browser={"viewport": {"width": 1366, "height": 900}, "isMobile": False},
        max_pages=6,
        patience_seconds=10.0,
    ),
    "mobile-thumb": Persona(
        id="mobile-thumb",
        name_en="One-thumb mobile user",
        name_zh="移动端拇指族",
        tagline_en="Browses a phone with one hand.",
        tagline_zh="单手拿手机浏览的普通用户。",
        description_en=(
            "A phone user in portrait orientation. Cares about tap-target size, horizontal "
            "overflow, text that is too small, and whether the main action is reachable with one thumb."
        ),
        description_zh=(
            "竖屏手机用户。关注按钮是否好点、有没有横向溢出、字号是否太小、"
            "主操作是否单手够得到。"
        ),
        browser={"viewport": {"width": 390, "height": 844}, "isMobile": True},
        max_pages=4,
        patience_seconds=6.0,
    ),
    "skeptical-veteran": Persona(
        id="skeptical-veteran",
        name_en="Skeptical veteran",
        name_zh="怀疑论老手",
        tagline_en="Trusts proof, not adjectives.",
        tagline_zh="只信证据，不信形容词。",
        description_en=(
            "An experienced buyer who has tried too many tools. Checks terms, refund rules, "
            "hidden limits and whether the claims match the actual product. Allergic to empty concept pages."
        ),
        description_zh=(
            "用过太多工具的老手。先看条款、退款规则、隐藏限制，再核对宣传和实际功能是否一致。"
            "对只有概念、没有可验证证据的页面非常警惕。"
        ),
        browser={"viewport": {"width": 1366, "height": 900}, "isMobile": False},
        max_pages=6,
        patience_seconds=9.0,
    ),
}

DEFAULT_PERSONA = "impatient-newbie"


def get_persona(persona_id: str) -> Persona | None:
    return PERSONAS.get(persona_id)
