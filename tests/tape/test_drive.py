"""The drive made of folders behaves as a drive does where it matters: one
cartridge at a time, nothing read from memory, no room given back."""

import errno

import pytest

from wl_xsavefile.tape.drive import DriveError, FolderDrive, NoCartridge


@pytest.fixture
def drive(tmp_path):
    return FolderDrive(tmp_path / "shelf", capacity_bytes=100)


def test_an_empty_drive_says_so(drive):
    with pytest.raises(NoCartridge, match="load"):
        drive.mount()


def test_what_was_written_is_there_after_an_unmount(drive):
    drive.load("one")
    (drive.mount() / "a").write_bytes(b"abc")
    drive.unmount()
    assert (drive.mount() / "a").read_bytes() == b"abc"


def test_a_path_kept_across_an_unmount_no_longer_works(drive):
    drive.load("one")
    kept = drive.mount()
    (kept / "a").write_bytes(b"abc")
    drive.unmount()
    drive.mount()
    with pytest.raises(OSError):
        (kept / "a").read_bytes()


def test_a_second_cartridge_is_another_folder(drive):
    drive.load("one")
    (drive.mount() / "a").write_bytes(b"abc")
    drive.unmount()
    drive.eject()
    drive.load("two")
    assert list(drive.mount().iterdir()) == []


def test_a_mounted_cartridge_cannot_be_ejected(drive):
    drive.load("one")
    drive.mount()
    with pytest.raises(DriveError, match="unmount"):
        drive.eject()


def test_deleting_a_file_gives_no_room_back(drive):
    drive.load("one")
    root = drive.mount()
    drive.charge(60)
    (root / "a").write_bytes(b"x" * 60)
    (root / "a").unlink()
    assert drive.free_bytes() == 40


def test_the_room_used_is_remembered_across_drives(drive, tmp_path):
    drive.load("one")
    drive.mount()
    drive.charge(60)
    drive.unmount()
    again = FolderDrive(tmp_path / "shelf", capacity_bytes=100)
    again.load("one")
    again.mount()
    assert again.free_bytes() == 40


def test_writing_past_the_capacity_fails(drive):
    drive.load("one")
    drive.mount()
    drive.charge(100)
    with pytest.raises(OSError) as caught:
        drive.charge(1)
    assert caught.value.errno == errno.ENOSPC


def test_room_is_only_known_while_mounted(drive):
    drive.load("one")
    with pytest.raises(DriveError, match="mounted"):
        drive.free_bytes()
