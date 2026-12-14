from __future__ import print_function

"""#1513 path adapter for the copied 0.8.2 layout override store."""

import os


USER_DIR = os.path.join('.', 'mods', 'configs', 'offline_lan_0922')


def _ensure_user_dir():
    if not os.path.isdir(USER_DIR):
        os.makedirs(USER_DIR)


def user_data_path(name):
    _ensure_user_dir()
    return os.path.abspath(os.path.join(USER_DIR, name))
