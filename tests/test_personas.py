from app.personas import PERSONAS, get_persona


def test_five_personas_are_registered():
    assert len(PERSONAS) == 5
    for persona in PERSONAS.values():
        assert persona.name_en and persona.name_zh
        assert persona.tagline_en and persona.tagline_zh
        assert persona.description_en and persona.description_zh
        assert persona.max_pages >= 4
        assert persona.patience_seconds >= 5


def test_skeptical_veteran_is_available():
    persona = get_persona("skeptical-veteran")
    assert persona is not None
    assert persona.name_zh == "怀疑论老手"
    assert persona.max_pages == 6
    assert persona.patience_seconds == 9.0
    assert persona.browser["isMobile"] is False
