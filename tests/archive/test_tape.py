from wl_xsavefile.archive.tape import TapeEntry, staging_manifest


def test_the_manifest_names_every_entry_with_its_digest():
    """A person carries this to the machine with the drive. Without the digest
    they cannot check the write, and checking the write is the point."""
    entries = [
        TapeEntry("2027-03-14_01", "/nas/archive/2027-03-14_01.zarr", 104_857_600, "ab" * 32),
        TapeEntry("2027-03-14_02", "/nas/archive/2027-03-14_02.zarr", 209_715_200, "cd" * 32),
    ]
    text = staging_manifest(entries)
    lines = text.split('\n')
    for entry in entries:
        # Session ID must appear as its own line, not just as a substring
        assert entry.session_id in lines
        assert entry.artifact_path in text
        assert entry.manifest_digest in text


def test_an_empty_manifest_says_so_rather_than_being_blank():
    text = staging_manifest([])
    assert text.strip()
    assert "no sessions" in text.lower()


def test_the_header_counts_archives_a_kiosk_folders_leftovers_among_them():
    """A kiosk folder's leftovers archive is staged beside the sessions'
    archives and is no session, so the header counts archives (the review's
    M7)."""
    entries = [
        TapeEntry("monka @ 2027-03-14 22:58:00", "monka/2027-03-14/2027-03-14_07.zarr", 1_000_000_000, "ab" * 32),
        TapeEntry("monkb @ 2027-03-14 22:58:00", "monkb/2027-03-14/2027-03-14_07.zarr", 2_000_000_000, "cd" * 32),
        TapeEntry("kiosk 2027-03-14_07 leftovers (/scratch/2027-03-14_07)", "_kiosk/2027-03-14_07.zarr",
                  500_000_000, "ef" * 32),
    ]
    assert staging_manifest(entries).split("\n")[:2] == ["Archives staged for tape", "3 archive(s), 3.5 GB total"]
