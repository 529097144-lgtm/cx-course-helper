"""构建变体。独立安装包各有一个固定值。"""
EDITION = "Light"
IS_LIGHT = EDITION == "Light"
EDITION_LABEL = "浅色版" if IS_LIGHT else "Unslop 版"
CDP_PORT = 9234 if IS_LIGHT else 9235
