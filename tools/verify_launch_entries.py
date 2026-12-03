"""Verify that a launcher download has only the launcher EXE as its entry."""

NORMAL_ENTRY = 'wot-0.9.22-offline-battles.exe'
_LAUNCH_SUFFIXES = ('.exe', '.bat', '.cmd', '.ps1')


def _root_launchers(archive):
    return [name for name in archive.namelist() if '/' not in name and
            name.lower().endswith(_LAUNCH_SUFFIXES)]


def verify_current_archive(archive):
    """Check a current release: the launcher EXE is its only launch entry.

    Detailed diagnostic logging is chosen on the launcher's Testing tab, so no
    batch or script entry ships beside the EXE.
    """
    launchers = _root_launchers(archive)
    if launchers != [NORMAL_ENTRY]:
        raise ValueError('Release must contain only the normal launch entry: %s' % launchers)
    return (NORMAL_ENTRY,)
