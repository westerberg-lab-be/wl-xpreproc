"""What a cartridge says about itself: its label, and the index that can
make the record again."""

import json

import pytest

from wl_xsavefile.tape import cartridge
from wl_xsavefile.tape.cartridge import ForeignCartridge

MADE = "2027-06-01T12:00:00"


def test_a_label_names_its_pair_its_side_and_its_partner():
    label = cartridge.label_for(1, "B", made_at=MADE)
    assert (label.label, label.pair, label.side, label.partner) == ("WL0001B", 1, "B", "WL0001A")


@pytest.mark.parametrize("pair", [0, 10000])
def test_a_pair_outside_the_labels_range_is_refused(pair):
    with pytest.raises(ValueError, match="1 to 9999"):
        cartridge.label_for(pair, "A", made_at=MADE)


def test_a_label_reads_back_and_a_blank_cartridge_has_none(tmp_path):
    assert cartridge.read_label(tmp_path) is None
    label = cartridge.label_for(12, "A", made_at=MADE)
    cartridge.write_label(tmp_path, label)
    assert cartridge.read_label(tmp_path) == label


def test_a_cartridge_with_anything_else_on_it_is_foreign(tmp_path):
    (tmp_path / "holiday.mov").write_bytes(b"x")
    with pytest.raises(ForeignCartridge):
        cartridge.read_label(tmp_path)
    with pytest.raises(ForeignCartridge):
        cartridge.write_label(tmp_path, cartridge.label_for(1, "A", made_at=MADE))
    assert [entry.name for entry in tmp_path.iterdir()] == ["holiday.mov"]


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"schema": "something-else/1", "label": "WL0001A"}'])
def test_a_label_that_is_not_ours_is_foreign(tmp_path, text):
    (tmp_path / cartridge.LABEL_NAME).write_text(text)
    with pytest.raises(ForeignCartridge):
        cartridge.read_label(tmp_path)


def test_a_labelled_cartridge_is_not_labelled_again(tmp_path):
    cartridge.write_label(tmp_path, cartridge.label_for(1, "A", made_at=MADE))
    with pytest.raises(ForeignCartridge, match="WL0001A"):
        cartridge.write_label(tmp_path, cartridge.label_for(2, "A", made_at=MADE))


def test_the_newest_index_is_read_and_none_is_written_over(tmp_path):
    assert cartridge.latest_index(tmp_path) is None
    first = cartridge.write_index(tmp_path, {"sets": [1]})
    second = cartridge.write_index(tmp_path, {"sets": [1, 2]})
    assert first != second and first.exists()
    assert cartridge.latest_index(tmp_path)["sets"] == [1, 2]


def test_a_damaged_newest_index_falls_back_to_the_one_before(tmp_path):
    cartridge.write_index(tmp_path, {"sets": [1]})
    newest = cartridge.write_index(tmp_path, {"sets": [1, 2]})
    whole = newest.read_text()
    newest.write_text(whole[: len(whole) // 2])
    assert cartridge.latest_index(tmp_path)["sets"] == [1]
    # Whole JSON, one value changed.
    changed = json.loads(whole)
    changed["sets"] = [1, 3]
    newest.write_text(json.dumps(changed))
    assert cartridge.latest_index(tmp_path)["sets"] == [1]
    # And the next one written does not take the damaged one's place.
    third = cartridge.write_index(tmp_path, {"sets": [4]})
    assert third != newest and cartridge.latest_index(tmp_path)["sets"] == [4]
