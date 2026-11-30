import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QToolButton

from linguafloat.config_transfer_ui import ProviderPresetDialog
from linguafloat.provider_presets import CLOUD_PRESETS
from test_credentials_ui import application, controller


@pytest.mark.parametrize("kind", ["go", "no_coding", "custom", *(f"cloud:{p.vendor}" for p in CLOUD_PRESETS)])
def test_preset_form_opens_without_static_explanations(application, kind):
    dialog = ProviderPresetDialog(kind)
    dialog.show()
    try:
        application.processEvents()
        labels = [label.text() for label in dialog.findChildren(QLabel) if label.isVisible()]
        static_explanations = ("已填入预设", "中国内地兼容地址", "须先在方舟开通模型")
        assert not [text for text in labels if any(note in text for note in static_explanations)]
        assert not dialog.status.text()
        if dialog.presets:
            assert dialog.address.text() == dialog.presets[0].base_url
            assert dialog.model.currentText() == dialog.presets[0].model
    finally:
        dialog.reject()


@pytest.mark.parametrize("frameless", [False, True])
def test_shared_dialog_uses_one_close_entry(application, frameless):
    dialog = ProviderPresetDialog("go")
    dialog.setWindowFlag(Qt.WindowType.FramelessWindowHint, frameless)
    dialog.show()
    application.processEvents()
    closes = [b for b in dialog.findChildren(QToolButton) if b.accessibleName() == "关闭弹窗"]
    assert len(closes) == int(frameless)
    dialog.key.setText("not-saved")
    if frameless:
        closes[0].click()
    else:
        dialog.close()
    assert dialog.result() == QDialog.DialogCode.Rejected and not dialog.key.text()


def test_official_menu_opens_the_vendor_form_and_preserves_legacy(controller, application, monkeypatch):
    from linguafloat.config import ProviderProfile

    c, keys, store = controller
    c.window.show()
    c.settings.providers.append(ProviderProfile("old-campus", "天津大学智能体广场", "https://campus.invalid/v1", "legacy"))
    keys["old-campus"] = "legacy-synthetic"
    store.save(c.settings)
    submenu = next(a.menu() for a in c.window.dashboard.add_button.menu().actions() if a.menu())
    assert len(submenu.actions()) == 5 and all("天津大学" not in a.text() for a in submenu.actions())
    opened = []

    def inspect(dialog):
        dialog.show()
        application.processEvents()
        assert dialog.preset_combo.isHidden() and dialog.name.isVisible() and dialog.address.isVisible()
        assert dialog.key.isVisible() and dialog.model.isVisible() and dialog.advanced_toggle.isVisible()
        assert dialog.fetch_models_button.isVisible() and dialog.test_button.isVisible()
        assert dialog.address.text().startswith("https://") and dialog.model.currentText()
        opened.append(dialog.name.text())
        dialog.key.setText("do-not-save")
        dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        return dialog.result()

    monkeypatch.setattr(ProviderPresetDialog, "exec", inspect)
    for action in submenu.actions():
        action.trigger()
    assert opened == [a.text() for a in submenu.actions()]
    assert store.load().providers[-1].id == "old-campus" and keys["old-campus"] == "legacy-synthetic"
    assert "do-not-save" not in keys.values()
