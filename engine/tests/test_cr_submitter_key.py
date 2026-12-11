from clipforge.campaigns.cr_submitter import post_key


def test_post_key():
    assert post_key("https://www.youtube.com/shorts/Z82d3nTAebk") == "Z82d3nTAebk"
    assert post_key("https://www.youtube.com/watch?v=Qw1Zt0ZUZZk") == "Qw1Zt0ZUZZk"
    assert post_key("https://www.instagram.com/reel/DAbc_12/") == "DAbc_12"
    assert post_key("https://example.com/x") is None
