from clipforge.campaigns.sync import _is_instructed


def test_ai_required_text_needs_real_instruction():
    pub = "Post UGC for Content Rewards, and get paid $3 per 1k views."
    assert not _is_instructed("Content Rewards", pub)
    assert _is_instructed("Link in bio", 'Your caption must include the text "Link in bio".')
    assert _is_instructed("Kesto", "Debes poner Kesto en la descripción")


def test_descriptions_and_labels_are_not_required_text():
    brief = '"description": "Stylit, the app that puts outfits on you with AI"\\nTexto obligatorio en la descripción'
    assert not _is_instructed("Stylit, the app that puts outfits on you with AI", brief)
    assert not _is_instructed("Texto obligatorio en la descripción", brief)
    assert _is_instructed("#Ad", "Include #Ad in every caption")
