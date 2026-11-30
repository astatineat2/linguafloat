"""Model identity for configuration cards; endpoint identity is deliberately separate."""
import re

import qtawesome as qta
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel

from linguafloat.assets import asset_path


BRANDS = (
    ("deepseek-harness", "DeepSeek Harness", r"(?:dsh|deepseek-harness)(?:[-.][a-z0-9][a-z0-9._-]*)?"),
    ("deepseek", "DeepSeek", r"deepseek[-_][a-z0-9][a-z0-9._-]*"),
    ("openai", "GPT / OpenAI", r"(?:gpt[-_][a-z0-9][a-z0-9._-]*|chatgpt[-_][a-z0-9][a-z0-9._-]*|o[134](?:-[a-z0-9][a-z0-9._-]*)?)"),
    ("qwen", "Qwen", r"qwen(?:[0-9][a-z0-9.]*)?(?:[-_][a-z0-9][a-z0-9._-]*)?"),
    ("zhipu", "GLM", r"glm[-_]?[0-9][a-z0-9._-]*"),
    ("doubao", "Doubao", r"doubao[-_][a-z0-9][a-z0-9._-]*"),
)
MODEL_NAMESPACES = {"openai", "deepseek", "deepseek-ai", "qwen", "z-ai", "zhipu", "bytedance",
                    "opencode", "opencode-go", "siliconflow", "dashscope", "volcengine"}


def model_brand(model_id):
    value = model_id.strip().casefold()
    tokens = value.split("/")
    if len(tokens) > 2 or (len(tokens) == 2 and tokens[0] not in MODEL_NAMESPACES):
        return "", ""
    for key, name, pattern in BRANDS:
        if re.fullmatch(pattern, tokens[-1]):
            return key, name
    return "", ""


class ModelBadge(QLabel):
    def __init__(self, model_id):
        super().__init__()
        key, name = model_brand(model_id)
        path = asset_path(f"model-icons/{key}.svg") if key else None
        self.icon = QIcon(str(path)) if path and path.is_file() else QIcon()
        branded = not self.icon.isNull()
        if not branded:
            self.icon = QIcon(str(asset_path("model-icons/neutral.svg")))
        if self.icon.isNull():
            self.icon = qta.icon("mdi6.cube-outline", color="#52667a")
        self.setObjectName("providerBadge")
        self.setProperty("modelBrand", key)
        self.setProperty("brandAsset", branded)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(44, 44)
        tooltip = f"模型：{name}（不代表官方直连）" if key else "模型品牌未知"
        self.setAccessibleName(tooltip)
        self.setToolTip(tooltip)
        self.refresh_pixmap()

    def refresh_pixmap(self):
        self.setPixmap(self.icon.pixmap(QSize(24, 24), self.devicePixelRatioF()))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_pixmap()
