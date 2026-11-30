from PySide6.QtWidgets import QLabel

from linguafloat.config import ProviderProfile
from linguafloat.config_dashboard import ConfigDashboard
from test_credentials_ui import application


def test_card_brand_tracks_model_not_channel(application):
    dashboard = ConfigDashboard()
    go = ProviderProfile("go", "GPT", "https://opencode.ai/zen/go/v1", "dsh", source_app="opencode")
    relay = ProviderProfile("relay", "DSH", "https://third-party.invalid/v1", "gpt-6.2-sol")
    unknown = ProviderProfile("unknown", "DeepSeek", "https://api.deepseek.com", "custom-gpt-6")

    def brand(profile):
        badge = dashboard.cards[profile.id].findChild(QLabel, "providerBadge")
        assert not badge.pixmap().isNull() and not badge.text()
        assert badge.property("brandAsset") is (profile.id != "unknown")
        if badge.property("modelBrand") == "openai":
            image = badge.pixmap().toImage()
            dark = sum(image.pixelColor(x, y).alpha() > 180 and image.pixelColor(x, y).lightness() < 60
                       for x in range(image.width()) for y in range(image.height()))
            assert dark > image.width() * image.height() / 8
        return badge.property("modelBrand")

    dashboard.set_profiles([go, relay, unknown], "go")
    assert [brand(p) for p in (go, relay, unknown)] == ["deepseek-harness", "openai", ""]
    go.model = "openai/gpt-6.2-sol"
    dashboard.set_profiles([go, relay, unknown], "go")
    assert brand(go) == brand(relay) == "openai"
    go.model = "deepseek-v4.1-flash"
    dashboard.set_profiles([go, relay, unknown], "go")
    assert brand(go) == "deepseek"
