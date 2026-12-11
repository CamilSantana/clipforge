from clipforge.campaigns.topics import account_accepts, campaign_topic


def test_campaign_topics():
    assert campaign_topic("Mumford & Sons / Chris Stapleton Live Performance", "Music") == "music"
    assert campaign_topic("Foltyn GTA 6 (YouTube)", "Gaming") == "gaming"
    assert campaign_topic("Blizzard - Overwatch Season 6 and Hudson Clipping") == "gaming"
    assert campaign_topic("BKB Highlights: Bare Knuckle KOs, Ready to Clip") == "sports"
    assert campaign_topic("It's Personal Podcast Clipping Campaign") == "streamers"
    assert campaign_topic("Samsung Galaxy Foldable Phone Clipping Campaign", "Technology") == "tech"
    assert campaign_topic("John Furrier + NYSE/theCUBE") == "business"
    assert campaign_topic("Random brand X", None, "") == "general"
    assert campaign_topic("Clip it", "Movies") == "film"


def test_account_routing():
    assigned = {"music", "gaming", "general"}
    assert account_accepts("music", "music", assigned)
    assert not account_accepts("gaming", "music", assigned)
    assert account_accepts("general", "anime", assigned)  # anime sin canal → general
    assert not account_accepts("general", "music", assigned)
    assert account_accepts(None, "music", assigned)


def test_topic_endpoint_and_account_setting(client, state):
    from clipforge.storage.models import Account, Campaign
    with state.sessions.begin() as db:
        db.add(Campaign(source="manual", external_id="t1", name="Some show", status="active"))
        db.add(Account(platform="youtube", external_id="UCx", handle="@x"))
    with state.sessions() as db:
        cid = db.query(Campaign).one().id
        aid = db.query(Account).one().id
    assert client.post(f"/api/campaigns/{cid}/topic", json={"topic": "film"}).status_code == 200
    assert client.post(f"/api/accounts/{aid}/settings", json={"topic": "music", "language": "en"},
                       ).status_code == 200
    assert client.post(f"/api/campaigns/{cid}/topic", json={"topic": "nope"}).status_code == 422
    with state.sessions() as db:
        assert db.get(Campaign, cid).topic == "film" and db.get(Account, aid).topic == "music"
