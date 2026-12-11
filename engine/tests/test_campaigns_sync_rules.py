from clipforge.campaigns.sync import _is_instructed


def test_ai_required_text_needs_real_instruction():
    pub = "Post UGC for Content Rewards, and get paid $3 per 1k views."
    assert not _is_instructed("Content Rewards", pub)
    assert _is_instructed("Link in bio", 'Your caption must include the text "Link in bio".')
    assert _is_instructed("Kesto", "Debes poner Kesto en la descripción")
