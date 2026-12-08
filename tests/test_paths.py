import sys

import pytest

import kavach


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 8.3 short names")
def test_long_sys_path_entries_are_shortened(tmp_path, monkeypatch):
    deep = tmp_path
    while len(str(deep)) < 150:
        deep = deep / "a_very_long_folder_name_here"
    deep.mkdir(parents=True)
    monkeypatch.setattr(sys, "path", [str(deep), "short"])
    kavach._short_sys_path()
    assert sys.path[1] == "short"                      # short entries untouched
    assert len(sys.path[0]) <= len(str(deep))          # long one shortened when Windows has a short name


def test_compiled_http_client_loads():
    import curl_cffi  # noqa: F401  - fails with 'filename too long' on deep installs without the fix
