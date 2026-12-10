"""The SN entry dialog's SN-list warning and the 'not captured yet' dialog."""
import re

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from sn_list import SnList
from ui.manual_sn_dialog import ManualSnDialog
from ui.sn_list_dialog import MissingDialog
from ui.theme import STYLESHEET


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLESHEET)
    return app


@pytest.fixture
def keep(qapp):
    made = []
    yield made.append
    for dialog in made:
        dialog.close()
        dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_typing_an_sn_outside_the_list_warns_but_can_still_be_used(keep):
    listed = SnList("lot_7.xlsx", ["12349520"])
    dialog = ManualSnDialog(None, "Board 2", "Board 2: enter its serial number", "", re.compile(r"^\d{8}$"), listed)
    keep(dialog)
    dialog.entry.setText("12349529")
    assert "NOT in the SN list (lot_7.xlsx)" in dialog.check_label.text()
    assert "matches this product's rule" in dialog.check_label.text()
    assert dialog.ok_btn.isEnabled()
    dialog.entry.setText("12349520")
    assert "✓ in the SN list" in dialog.check_label.text() and "NOT" not in dialog.check_label.text()
    dialog.ok_btn.click()
    assert dialog.value() == "12349520"


def test_without_a_list_only_the_rule_is_checked(keep):
    dialog = ManualSnDialog(None, "Board 1", "enter", "", re.compile(r"^\d{8}$"))
    keep(dialog)
    dialog.entry.setText("12349529")
    assert dialog.check_label.text() == "✓ matches this product's rule"


def test_missing_sns_are_listed_and_saved(keep, tmp_path):
    listed = SnList("lot_7.xlsx", ["12349520", "12349521", "12349522"], imported_at="2026-12-10 08:00:00")
    listed.mark_captured(["12349521"])
    target = tmp_path / "out" / "lot_7_missing.csv"
    target.parent.mkdir()
    asked = []
    dialog = MissingDialog(None, listed, ask_path=lambda parent, suggested: asked.append(suggested) or str(target))
    keep(dialog)
    assert dialog.text.toPlainText().splitlines() == ["12349520", "12349522"]
    dialog.save_btn.click()
    assert asked == ["lot_7_missing.txt"]
    assert target.read_text(encoding="utf-8-sig").splitlines() == ["SN", "12349520", "12349522"]
    assert "Saved 2 SNs" in dialog.message.text()


def test_saving_to_a_folder_that_does_not_exist_says_so(keep, tmp_path):
    listed = SnList("lot.xlsx", ["12349520"])
    dialog = MissingDialog(None, listed, ask_path=lambda *_: str(tmp_path / "nope" / "x.txt"))
    keep(dialog)
    dialog.save_btn.click()
    assert dialog.message.text().startswith("Could not save")


def test_nothing_to_save_once_everything_is_captured(keep):
    listed = SnList("lot.xlsx", ["12349520"])
    listed.mark_captured(["12349520"])
    dialog = MissingDialog(None, listed)
    keep(dialog)
    assert not dialog.save_btn.isEnabled() and dialog.text.toPlainText() == ""
