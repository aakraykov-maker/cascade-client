"""Local checks for version.py. Run: python test_version.py"""

from __future__ import annotations

import re
from pathlib import Path
from tempfile import TemporaryDirectory

from version import (
    APP_VERSION,
    compare,
    is_newer,
    is_test_version,
    parse_version,
    read_program_version,
    strip_release_tag,
    write_program_version,
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    # Suffix shipped in 0.1.1releasetest.1. The installed client uses this
    # when it decides a prerelease is eligible.
    installed_suffix = re.compile(r"(?:\d|beta|fix|release)test(?:\.\d+)?$", re.IGNORECASE)
    # Older 0.1.1release matcher omitted "release" and rejects releasetest.N.
    shipped_suffix = re.compile(r"(?:\d|beta|fix)test(?:\.\d+)?$", re.IGNORECASE)
    tag = "v" + APP_VERSION
    expect(APP_VERSION == "0.1.2releasetest.1", "APP_VERSION")
    expect(is_newer("0.1.1release", "0.1.0release"), "0.1.1release newer than 0.1.0release")
    expect(not is_test_version("0.1.1release"), "0.1.1release is not a test build")
    expect(not is_test_version("0.1.2release"), "0.1.2release is not a test build")
    expect(not is_test_version("v0.1.2release"), "v0.1.2release is not a test build")
    expect(is_test_version(APP_VERSION), "0.1.2releasetest.1 is a test build")
    expect(is_test_version(tag), "v0.1.2releasetest.1 is a test build")
    expect(is_test_version("0.1.1releasetest.2"), "0.1.1releasetest.2 stays a test build")
    expect(is_newer(APP_VERSION, "0.1.2release"), "0.1.2releasetest.1 newer than 0.1.2release")
    expect(is_newer(APP_VERSION, "0.1.1releasetest.2"), "0.1.2releasetest.1 newer than releasetest.2")
    expect(is_newer(APP_VERSION, "0.1.1releasetest.1"), "0.1.2releasetest.1 newer than releasetest.1")
    expect(is_test_version("v0.1.1releasetest.1"), "expanded suffix still counts releasetest.N")
    expect(bool(installed_suffix.search(strip_release_tag(tag).casefold())), "installed suffix accepts this tag")
    expect(not installed_suffix.search("0.1.2release"), "installed suffix rejects 0.1.2release")
    expect(not shipped_suffix.search(strip_release_tag(tag).casefold()), "0.1.1release suffix rejects releasetest.1")
    expect(not shipped_suffix.search("0.1.1releasetest.1"), "shipped suffix rejects releasetest.1")
    expect(is_newer(APP_VERSION, "0.1.1release"), "test build is newer than 0.1.1release")
    expect(is_newer(tag, "0.1.1release"), "v tag is newer than 0.1.1release")
    expect(is_newer(tag, "0.1.2release"), "v tag is newer than 0.1.2release")
    expect(is_newer(tag, "0.1.1releasetest.2"), "v tag is newer than releasetest.2")
    expect(parse_version("0.0.2fix3") == (0, 0, 2, "fix", 3), "parse 0.0.2fix3")
    expect(parse_version("0.0.2fix4") == (0, 0, 2, "fix", 4), "parse 0.0.2fix4")
    expect(parse_version("0.0.2fix5") == (0, 0, 2, "fix", 5), "parse 0.0.2fix5")
    expect(parse_version("0.0.2fix6") == (0, 0, 2, "fix", 6), "parse 0.0.2fix6")
    expect(parse_version("0.0.2fix7") == (0, 0, 2, "fix", 7), "parse 0.0.2fix7")
    expect(parse_version("0.0.2fix8") == (0, 0, 2, "fix", 8), "parse 0.0.2fix8")
    expect(parse_version("0.0.3beta") == (0, 0, 3, "beta"), "parse 0.0.3beta")
    expect(compare("0.0.2fix2", "0.0.2fix3") == -1, "0.0.2fix2 < 0.0.2fix3")
    expect(compare("0.0.2fix3", "0.0.2fix4") == -1, "0.0.2fix3 < 0.0.2fix4")
    expect(compare("0.0.2fix4", "0.0.2fix5") == -1, "0.0.2fix4 < 0.0.2fix5")
    expect(compare("0.0.2fix5", "0.0.2fix6") == -1, "0.0.2fix5 < 0.0.2fix6")
    expect(compare("0.0.2fix6", "0.0.2fix7") == -1, "0.0.2fix6 < 0.0.2fix7")
    expect(compare("0.0.2fix7", "0.0.2fix8") == -1, "0.0.2fix7 < 0.0.2fix8")
    expect(is_newer("0.0.2fix3", "0.0.2fix2"), "0.0.2fix3 newer remote")
    expect(is_newer("0.0.2fix4", "0.0.2fix3"), "0.0.2fix4 newer remote")
    expect(is_newer("0.0.2fix5", "0.0.2fix4"), "0.0.2fix5 newer remote")
    expect(is_newer("0.0.2fix6", "0.0.2fix5"), "0.0.2fix6 newer remote")
    expect(is_newer("0.0.2fix7", "0.0.2fix6"), "0.0.2fix7 newer remote")
    expect(is_newer("0.0.2fix8", "0.0.2fix7"), "0.0.2fix8 newer remote")
    expect(is_newer("0.0.3beta", "0.0.2fix8"), "0.0.3beta newer remote")
    expect(is_newer("0.0.3betatest", "0.0.3beta"), "0.0.3betatest newer than 0.0.3beta")
    expect(is_test_version("0.0.3betatest"), "0.0.3betatest is test")
    expect(is_test_version("v0.0.3betatest"), "v tag test")
    expect(is_test_version("0.0.3betatest.1"), "0.0.3betatest.1 is test")
    expect(is_test_version("v0.0.3betatest.2"), "v tag test.2")
    expect(is_test_version("0.0.3betatest.3"), "0.0.3betatest.3 is test")
    expect(is_newer("0.0.3betatest.3", "0.0.3betatest.2"), "betatest.3 newer than .2")
    expect(is_newer("0.0.3betatest.4", "0.0.3betatest.3"), "betatest.4 newer than .3")
    expect(is_test_version("0.0.3betatest.4"), "0.0.3betatest.4 is test")
    expect(is_newer("0.0.3betatest.5", "0.0.3betatest.4"), "betatest.5 newer than .4")
    expect(is_newer("0.0.3betatest.5", "0.0.3betatest"), "betatest.5 newer than unnumbered")
    expect(is_test_version("0.0.3betatest.5"), "0.0.3betatest.5 is test")
    expect(is_newer("0.0.3betatest.6", "0.0.3betatest.5"), "betatest.6 newer than .5")
    expect(is_test_version("0.0.3betatest.6"), "0.0.3betatest.6 is test")
    expect(is_newer("0.0.3betatest.7", "0.0.3betatest.6"), "betatest.7 newer than .6")
    expect(is_test_version("0.0.3betatest.7"), "0.0.3betatest.7 is test")
    expect(is_newer("0.0.3betatest.8", "0.0.3betatest.7"), "betatest.8 newer than .7")
    expect(is_test_version("0.0.3betatest.8"), "0.0.3betatest.8 is test")
    expect(is_newer("0.0.3betatest.9", "0.0.3betatest.8"), "betatest.9 newer than .8")
    expect(is_test_version("0.0.3betatest.9"), "0.0.3betatest.9 is test")
    expect(is_newer("0.0.4beta", "0.0.3betatest.9"), "0.0.4beta newer than 0.0.3betatest.9")
    expect(is_newer("0.0.4beta", "0.0.3beta"), "0.0.4beta newer than 0.0.3beta")
    expect(not is_test_version("0.0.4beta"), "0.0.4beta is not test")
    expect(is_test_version("0.0.4betatest.3"), "0.0.4betatest.3 is test")
    expect(is_test_version("0.0.4betatest.4"), "0.0.4betatest.4 is test")
    expect(is_newer("0.0.4betatest.4", "0.0.4betatest.3"), "betatest.4 newer than .3")
    expect(is_newer("0.0.4betatest.4", "0.0.4beta"), "0.0.4betatest.4 newer than 0.0.4beta")
    expect(is_test_version("0.0.4betatest.5"), "0.0.4betatest.5 is test")
    expect(is_newer("0.0.4betatest.5", "0.0.4betatest.4"), "betatest.5 newer than .4")
    expect(is_test_version("0.0.4betatest.6"), "0.0.4betatest.6 is test")
    expect(is_newer("0.0.4betatest.6", "0.0.4betatest.5"), "betatest.6 newer than .5")
    expect(is_test_version("0.0.4betatest.7"), "0.0.4betatest.7 is test")
    expect(is_newer("0.0.4betatest.7", "0.0.4betatest.6"), "betatest.7 newer than .6")
    expect(is_test_version("0.0.4betatest.8"), "0.0.4betatest.8 is test")
    expect(is_newer("0.0.4betatest.8", "0.0.4betatest.7"), "betatest.8 newer than .7")
    expect(is_test_version("0.0.4betatest.9"), "0.0.4betatest.9 is test")
    expect(is_newer("0.0.4betatest.9", "0.0.4betatest.8"), "betatest.9 newer than .8")
    expect(is_test_version("0.0.4betatest.10"), "0.0.4betatest.10 is test")
    expect(is_newer("0.0.4betatest.10", "0.0.4betatest.9"), "betatest.10 newer than .9")
    expect(is_test_version("0.0.4betatest.11"), "0.0.4betatest.11 is test")
    expect(is_newer("0.0.4betatest.11", "0.0.4betatest.10"), "betatest.11 newer than .10")
    expect(is_test_version("0.0.4betatest.12"), "0.0.4betatest.12 is test")
    expect(is_newer("0.0.4betatest.12", "0.0.4betatest.11"), "betatest.12 newer than .11")
    expect(is_test_version("0.0.4betatest.13"), "0.0.4betatest.13 is test")
    expect(is_newer("0.0.4betatest.13", "0.0.4betatest.12"), "betatest.13 newer than .12")
    expect(is_test_version("0.0.4betatest.14"), "0.0.4betatest.14 is test")
    expect(is_newer("0.0.4betatest.14", "0.0.4betatest.13"), "betatest.14 newer than .13")
    expect(is_test_version("0.0.4betatest.15"), "0.0.4betatest.15 is test")
    expect(is_newer("0.0.4betatest.15", "0.0.4betatest.14"), "betatest.15 newer than .14")
    expect(is_test_version("0.0.4betatest.16"), "0.0.4betatest.16 is test")
    expect(is_newer("0.0.4betatest.16", "0.0.4betatest.15"), "betatest.16 newer than .15")
    expect(is_test_version("0.0.4betatest.17"), "0.0.4betatest.17 is test")
    expect(is_newer("0.0.4betatest.17", "0.0.4betatest.16"), "betatest.17 newer than .16")
    expect(is_test_version("0.0.4betatest.18"), "0.0.4betatest.18 is test")
    expect(is_newer("0.0.4betatest.18", "0.0.4betatest.17"), "betatest.18 newer than .17")
    expect(is_test_version("0.0.3test"), "digit then test")
    expect(is_test_version("0.0.2fixtest"), "fix then test")
    expect(not is_test_version("0.0.3beta"), "beta is not test")
    expect(not is_test_version("latest"), "latest is not test")
    expect(not is_test_version("contest"), "contest is not test")
    expect(not is_test_version("0.0.3beta-latest"), "latest suffix is not test")
    expect(not is_test_version("0.0.3betatest.x"), "letter after test is not numbered test")
    expect(parse_version("0.0.2") == (0, 0, 2), "parse 0.0.2")
    expect(parse_version("v0.0.2") == (0, 0, 2), "parse v0.0.2")
    expect(parse_version("0.0.2fix") == (0, 0, 2, "fix"), "parse 0.0.2fix")
    expect(parse_version("0.0.2fix2") == (0, 0, 2, "fix", 2), "parse 0.0.2fix2")
    expect(compare("0.0.2", "0.0.2") == 0, "equal")
    expect(compare("v0.0.2", "0.0.2") == 0, "v equal")
    expect(compare("0.0.2", "0.0.2fix") == -1, "0.0.2 < 0.0.2fix")
    expect(compare("0.0.2fix", "0.0.2fix2") == -1, "0.0.2fix < 0.0.2fix2")
    expect(compare("0.0.2fix2", "0.0.3") == -1, "0.0.2fix2 < 0.0.3")
    expect(compare("0.0.2fix", "0.0.2") == 1, "suffix newer")
    expect(compare("0.0.2", "0.0.3") == -1, "2 < 3")
    expect(not is_newer("0.0.2", "0.0.2"), "same is not newer")
    expect(not is_newer("0.0.2", "0.0.2fix"), "older remote")
    expect(is_newer("0.0.2fix", "0.0.2"), "suffix newer remote")
    expect(is_newer("0.0.3", "0.0.2fix2"), "0.0.3 newer remote")
    expect(compare("0.0.2FIX", "0.0.2fix") == 0, "casefold letters")
    expect(strip_release_tag("v0.0.2fix") == "0.0.2fix", "strip one v")
    expect(strip_release_tag("0.0.2fix") == "0.0.2fix", "already stripped")
    with TemporaryDirectory() as raw:
        dest = Path(raw)
        expect(read_program_version(dest) is None, "missing version file")
        write_program_version(dest, "v0.0.2fix")
        expect(read_program_version(dest) == "0.0.2fix", "wrote stripped tag")
    print("version tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
