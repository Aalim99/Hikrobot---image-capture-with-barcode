import json

from profiles import Profile, ProfileStore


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
