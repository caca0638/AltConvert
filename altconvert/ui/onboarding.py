"""First-run welcome & quick setup dialog for AltConvert."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from altconvert import __app_name__, __version__
from altconvert.config import AppConfig
from altconvert.engines import EngineRegistry
from altconvert.i18n import t
from altconvert.shell_integration import (
    install_context_menu,
    is_context_menu_installed,
    uninstall_context_menu,
)
from altconvert.ui.theme import (
    apply_windows_titlebar_theme,
    build_app_palette,
    build_app_stylesheet,
)


class OnboardingDialog(QDialog):
    """3-step first-run onboarding guide with optional quick Windows integration."""

    def __init__(
        self,
        config: AppConfig,
        registry: EngineRegistry,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._registry = registry
        self.setWindowTitle(f"{t('onboarding.title')} — {__app_name__} v{__version__}")
        self.setMinimumSize(540, 460)
        self.setModal(True)
        self.setPalette(build_app_palette(config.theme))
        self.setStyleSheet(build_app_stylesheet(config.theme))
        apply_windows_titlebar_theme(int(self.winId()), config.theme)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        title = QLabel(f"{t('onboarding.title')}  v{__version__}", self)
        title.setProperty("heading", "true")
        title.setStyleSheet("font-size: 19px; font-weight: 700;")
        root.addWidget(title)

        sub = QLabel(t("onboarding.subtitle"), self)
        sub.setProperty("muted", "true")
        sub.setWordWrap(True)
        root.addWidget(sub)

        for head_key, desc_key in (
            ("onboarding.step1_title", "onboarding.step1_desc"),
            ("onboarding.step2_title", "onboarding.step2_desc"),
        ):
            card = QFrame(self)
            card.setProperty("card", "true")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(14, 12, 14, 12)
            c_lay.setSpacing(4)
            h_lbl = QLabel(t(head_key), card)
            h_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
            d_lbl = QLabel(t(desc_key), card)
            d_lbl.setProperty("muted", "true")
            d_lbl.setWordWrap(True)
            c_lay.addWidget(h_lbl)
            c_lay.addWidget(d_lbl)
            root.addWidget(card)

        setup_card = QFrame(self)
        setup_card.setProperty("card", "true")
        s_lay = QVBoxLayout(setup_card)
        s_lay.setContentsMargins(14, 12, 14, 12)
        s_lay.setSpacing(8)

        s_head = QLabel(t("onboarding.step3_title"), setup_card)
        s_head.setStyleSheet("font-weight: 700; font-size: 13px;")
        s_lay.addWidget(s_head)

        self.ctx_check = QCheckBox(t("onboarding.opt_context_menu"), setup_card)
        self.ctx_check.setChecked(
            is_context_menu_installed() or self._config.context_menu_enabled
        )
        s_lay.addWidget(self.ctx_check)

        self.startup_check = QCheckBox(t("onboarding.opt_startup"), setup_card)
        self.startup_check.setChecked(self._config.start_with_windows)
        s_lay.addWidget(self.startup_check)

        all_eng = self._registry.all_engines()
        ready_cnt = sum(1 for e in all_eng if self._registry.is_available(e.id))
        eng_lbl = QLabel(
            t("onboarding.engines_summary", ready=ready_cnt, total=len(all_eng)),
            setup_card,
        )
        eng_lbl.setProperty("muted", "true")
        s_lay.addWidget(eng_lbl)
        root.addWidget(setup_card)

        root.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        start_btn = QPushButton(t("onboarding.start_btn"), self)
        start_btn.setProperty("primary", "true")
        start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        start_btn.setMinimumWidth(160)
        start_btn.clicked.connect(self._on_finish)
        footer.addWidget(start_btn)
        root.addLayout(footer)

    def reject(self) -> None:
        if not self._config.first_run_completed:
            self._config.first_run_completed = True
            self._config.save()
        super().reject()

    def _on_finish(self) -> None:
        from altconvert.ui.tray import set_windows_startup

        self._config.first_run_completed = True
        self._config.start_with_windows = self.startup_check.isChecked()
        want_ctx = self.ctx_check.isChecked()
        if want_ctx:
            if not is_context_menu_installed():
                ok, _msg = install_context_menu()
                self._config.context_menu_enabled = ok
            else:
                self._config.context_menu_enabled = True
        elif is_context_menu_installed():
            ok, _msg = uninstall_context_menu()
            self._config.context_menu_enabled = not ok
        else:
            self._config.context_menu_enabled = False
        set_windows_startup(self._config.start_with_windows)
        self._config.save()
        self.accept()
