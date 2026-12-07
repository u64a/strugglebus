"""browser-started: a worker's job watched for web browsers (u64-security 37527/37538)."""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from workerhost import browsers, winapi
from workerhost.browsers import BrowserWatch

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
GIT = r"C:\Program Files\Git\cmd\git.exe"


def reader(images: dict[int, str], modules: dict[int, set[str] | None] | None = None):
    modules = modules or {}
    calls: list[int] = []

    def modules_of(pid):
        calls.append(pid)
        return modules.get(pid, {"kernel32.dll", "ntdll.dll"})
    return (lambda pid: images.get(pid, "")), modules_of, calls


def test_a_browser_in_the_job_is_reported_once_per_task_whatever_its_process_count():
    image_of, modules_of, _ = reader({1: GIT, 2: EDGE, 3: EDGE, 4: EDGE})
    w = BrowserWatch()
    assert w.check([1, 2, 3], image_of, modules_of) == ["msedge"]
    assert w.check([1, 2, 3, 4], image_of, modules_of) == []        # a new Edge process: already reported


@pytest.mark.parametrize("leaf, code", [
    ("msedge.exe", "msedge"), ("MSEDGE.EXE", "msedge"), ("chrome.exe", "chrome"), ("chromium.exe", "chromium"),
    ("chrome-headless-shell.exe", "chrome-headless-shell"), ("headless_shell.exe", "chrome-headless-shell"),
    ("firefox.exe", "firefox"),
])
def test_each_known_browser_has_its_own_fixed_code(leaf, code):
    image_of, modules_of, _ = reader({7: "C:\\x\\" + leaf})
    assert BrowserWatch().check([7], image_of, modules_of) == [code]
    assert code in browsers.CODES


def test_two_browsers_are_two_codes():
    image_of, modules_of, _ = reader({1: EDGE, 2: r"C:\pw\chromium-1200\chrome-win\chrome.exe"})
    assert BrowserWatch().check([1, 2], image_of, modules_of) == ["msedge", "chrome"]


@pytest.mark.parametrize("elf", ["chrome_elf.dll", "msedge_elf.dll"])
def test_a_renamed_chromium_is_caught_by_its_elf_module(elf):
    image_of, modules_of, _ = reader({5: r"C:\sb-workers\w01\tmp\git.exe"}, {5: {"ntdll.dll", elf}})
    assert BrowserWatch().check([5], image_of, modules_of) == ["other-chromium"]


def test_a_known_browser_is_named_without_reading_its_modules():
    image_of, modules_of, calls = reader({2: EDGE})
    BrowserWatch().check([2], image_of, modules_of)
    assert calls == []


def test_ordinary_processes_are_looked_at_for_a_few_ticks_then_let_go_never_reported():
    image_of, modules_of, calls = reader({1: GIT, 2: r"C:\Program Files\nodejs\node.exe"})
    w = BrowserWatch()
    for _ in range(browsers.MAX_TRIES + 2):
        assert w.check([1, 2], image_of, modules_of) == []
    assert calls == [1, 2] * browsers.MAX_TRIES
    assert {1, 2} <= w.done


def test_a_renamed_chromium_caught_before_its_elf_module_loads_is_found_on_a_later_tick():
    modules = {4: {"ntdll.dll", "renamed.exe"}}           # what the real Windows test saw of a just-started process
    image_of, modules_of, _ = reader({4: r"C:\renamed.exe"}, modules)
    w = BrowserWatch()
    assert w.check([4], image_of, modules_of) == []
    modules[4] = {"ntdll.dll", "kernel32.dll", "chrome_elf.dll"}
    assert w.check([4], image_of, modules_of) == ["other-chromium"]


def test_a_process_that_cant_be_read_yet_is_tried_again_then_let_go():
    images = {3: r"C:\renamed\x.exe"}
    modules = {3: None}                                  # still starting: its modules can't be read
    image_of, modules_of, calls = reader(images, modules)
    w = BrowserWatch()
    for _ in range(browsers.MAX_TRIES):
        assert w.check([3], image_of, modules_of) == []
    assert calls == [3] * browsers.MAX_TRIES
    w.check([3], image_of, modules_of)
    assert calls == [3] * browsers.MAX_TRIES             # let go after MAX_TRIES


def test_a_process_read_on_its_second_try_is_still_reported():
    modules = {3: None}
    image_of, modules_of, _ = reader({3: r"C:\renamed\x.exe"}, modules)
    w = BrowserWatch()
    assert w.check([3], image_of, modules_of) == []
    modules[3] = {"chrome_elf.dll"}
    assert w.check([3], image_of, modules_of) == ["other-chromium"]


def test_a_gone_process_is_let_go_without_reading_its_modules():
    image_of, modules_of, calls = reader({})
    w = BrowserWatch()
    for _ in range(browsers.MAX_TRIES + 1):
        w.check([9], image_of, modules_of)
    assert calls == []
    assert 9 in w.done


def test_one_check_looks_at_a_bounded_number_of_new_processes():
    n = browsers.MAX_NEW_PER_CHECK
    image_of, modules_of, calls = reader({pid: GIT for pid in range(n + 10)} | {n + 5: EDGE})
    w = BrowserWatch()
    assert w.check(range(n + 10), image_of, modules_of) == []      # Edge is past the bound this time
    assert len(calls) == n
    assert w.check(range(n + 10), image_of, modules_of) == ["msedge"]


def test_codes_are_fixed_words_the_bus_accepts():
    from workerhost import hostevents
    for code in browsers.CODES:
        assert hostevents.KINDS["code"].fullmatch(code), code


# --- the Windows calls, for real ------------------------------------------------------------------------------------

windows = pytest.mark.skipif(os.name != "nt", reason="Windows only")


@windows
def test_a_job_lists_its_processes_and_their_images_and_modules():
    job = winapi.Job()
    child = None
    try:
        child = winapi.start_in_job([sys.executable, "-c", "import time; time.sleep(30)"], job,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ids = job.process_ids()
        assert child.pid in ids
        image = winapi.process_image(child.pid)
        assert os.path.normcase(image) == os.path.normcase(os.path.realpath(sys.executable)) or \
            image.lower().endswith(("python.exe", "python3.exe", "pythonw.exe"))
        modules: set[str] | None = None
        deadline = time.monotonic() + 10                  # a just-started process shows only ntdll and its image
        while time.monotonic() < deadline:
            modules = winapi.process_modules(child.pid)
            if modules and "kernel32.dll" in modules:
                break
            time.sleep(0.05)
        assert modules and "kernel32.dll" in modules and not modules & browsers.ELF_MODULES
    finally:
        job.terminate()
        if child is not None:
            child.wait(timeout=10)
        job.close()
    assert job.process_ids() == []                       # a closed job lists nothing


@windows
def test_a_process_that_isnt_there_reads_as_nothing():
    assert winapi.process_image(0x7FFFFFF0) == ""
    assert winapi.process_modules(0x7FFFFFF0) is None
