import json
import re

import pytest

from profiles import Profile, ProfileStore, pattern_for


def test_missing_file_creates_one_profile_and_takes_over_the_old_scan_area(tmp_path):
    path = tmp_path / "profiles.json"
    store = ProfileStore.load(path, legacy_roi=[0.1, 0.2, 0.3, 0.4])

    assert path.exists()
    assert store.names == [Profile().name]
    assert store.active_profile.scan_area == [0.1, 0.2, 0.3, 0.4]
    assert store.active_profile.sn_pattern == r"^\d{8}$" and store.active_profile.board_code == "1d"


def test_round_trip(tmp_path):
    path = tmp_path / "profiles.json"
    store = ProfileStore.load(path)
    store.put(Profile(name="QR boards", board_code="2d", sn_pattern=r"^SN\d+$", panel_enabled=False,
                      expected_boards=4, geometry={"dx": 1.0, "dy": 2.0, "w": 3.0, "h": 4.0}))
    store.set_active("QR boards")
    store.save()

    again = ProfileStore.load(path)
    assert again.names == [Profile().name, "QR boards"]
    active = again.active_profile
    assert (active.name, active.board_code, active.panel_enabled, active.expected_boards) == ("QR boards", "2d", False, 4)
    assert active.geometry["w"] == 3.0


def test_corrupt_file_is_kept_as_backup_not_lost(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text("{not json")
    store = ProfileStore.load(path)
    assert (tmp_path / "profiles.json.bak").read_text(encoding="utf-8") == "{not json"
    assert len(store.profiles) == 1


def test_a_save_cut_short_leaves_the_old_profiles(tmp_path, monkeypatch):
    import profiles

    path = tmp_path / "profiles.json"
    store = ProfileStore([Profile(name="Product A")], "Product A", path)
    store.save()
    before = path.read_text(encoding="utf-8")

    def power_cut(src, dst):
        raise OSError("power cut")

    monkeypatch.setattr(profiles.os, "replace", power_cut)
    store.put(Profile(name="Product B"))
    try:
        store.save()
    except OSError:
        pass
    assert path.read_text(encoding="utf-8") == before
    assert ProfileStore.load(path).names == ["Product A"]


def test_unknown_keys_and_bad_values_are_tolerated():
    p = Profile.from_dict({"name": "X", "board_code": "3d", "expected_boards": "-2", "future_option": 1,
                           "scan_area": "nonsense", "geometry": [1, 2], "background_tolerance": "x"})
    assert p.board_code == "1d" and p.expected_boards == 0 and p.scan_area is None and p.geometry is None
    assert p.background_tolerance == 18.0


def test_errors_explain_what_is_wrong():
    assert Profile().errors() == []
    assert any("valid regular expression" in e for e in Profile(sn_pattern="([").errors())
    assert any("empty" in e for e in Profile(sn_pattern="").errors())
    assert any("panel pattern" in e for e in Profile(panel_pattern="[").errors())
    assert any("name" in e for e in Profile(name="  ").errors())


def test_rename_remove_and_active(tmp_path):
    store = ProfileStore.load(tmp_path / "p.json")
    first = store.active_profile.name
    store.put(Profile(name="B"))
    store.set_active("B")
    store.put(Profile(name="B2"), old_name="B")
    assert store.active == "B2" and "B" not in store.names

    store.remove("B2")
    assert store.active == first
    store.remove(first)                       # the last profile is never removed
    assert store.names == [first]


def test_file_is_plain_json(tmp_path):
    path = tmp_path / "p.json"
    ProfileStore.load(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"active", "profiles"} and data["profiles"][0]["sn_pattern"] == r"^\d{8}$"


def test_outline_buffer_defaults_for_old_files_and_is_kept_in_range():
    assert Profile.from_dict({"name": "old"}).outline_buffer == 0.10
    assert Profile.from_dict({"outline_buffer": 0.25}).outline_buffer == 0.25
    assert Profile.from_dict({"outline_buffer": 7}).outline_buffer == 0.5
    assert Profile.from_dict({"outline_buffer": -1}).outline_buffer == 0.0
    assert Profile.from_dict({"outline_buffer": "wide"}).outline_buffer == 0.10
    assert Profile.from_dict({"outline_buffer": float("nan")}).outline_buffer == 0.10


@pytest.mark.parametrize("code,pattern", [
    ("12345678", r"^\d{8}$"),
    ("1234B56B7654321-000008", r"^\d{4}[A-Z]\d{2}[A-Z]\d{7}-\d{6}$"),
    ("PN1000001", r"^[A-Z]{2}\d{7}$"),
    ("UPN-SAMPLE-0001", r"^[A-Z]{3}-[A-Z]{6}-\d{4}$"),
    ("ab1", r"^[a-z]{2}\d$"),
    ("A.B+C", r"^[A-Z]\.[A-Z]\+[A-Z]$"),
    ("01234\x1d21AB", r"^\d{5}\x1d\d{2}[A-Z]{2}$"),     # GS1: the group separator stays exact
    ("", ""),
])
def test_a_pattern_is_made_from_a_code_read_under_the_camera(code, pattern):
    assert pattern_for(code) == pattern
    if code:
        assert re.search(pattern, code)


def test_a_pattern_made_from_a_code_takes_its_siblings_but_not_other_shapes():
    regex = re.compile(pattern_for("1234B56B7654321-000008"))
    assert regex.search("1234T56T7654321-000123")          # same shape: another board of the product
    assert not regex.search("1234B56B7654321-00008")         # one digit short
    assert not regex.search("1234B56B7654321000008")         # no dash
    assert not regex.search("x1234B56B7654321-000008")       # anchored at both ends
    assert not regex.search("12349524")


def test_the_sn_rule_in_words():
    assert Profile().sn_rule() == r"1D barcode, pattern ^\d{8}$"
    assert Profile(board_code="2d", sn_pattern="^[A-Z0-9]+$").sn_rule() == "2D code, pattern ^[A-Z0-9]+$"
    assert Profile(sn_pattern="").sn_rule() == "1D barcode, no pattern"
