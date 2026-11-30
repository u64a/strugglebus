"""The pure rules of workerhost/salvage.py (B-64; u64-security #humans 30082)."""
from workerhost import salvage


def test_the_wip_ref_is_never_a_task_branch():
    assert salvage.wip_ref("6f1c2b9e-4d3a") == "refs/heads/wip/6f1c2b9e-4d3a"
    assert salvage.wip_ref("a b/../c") == "refs/heads/wip/a-b-..-c"


def test_a_binary_file_is_refused():
    assert salvage.binary_files("-\t-\tdist/x.whl\n3\t1\tREADME.md\n") == ["dist/x.whl"]
    assert salvage.refusal("-\t-\tdist/x.whl\n", "") == "binary"


def test_too_much_is_refused():
    assert salvage.refusal("1\t0\tbig.txt\n", "+" + "x" * 100, cap=50) == "too-big"


def test_secret_shapes_in_added_lines_are_refused():
    shapes = [
        "gh" + "p_" + "A" * 36,
        "github" + "_pat_" + "B" * 50,
        "sk" + "-ant-" + "C" * 30,
        "sb1" + "_" + "D" * 30,
        "-----BEGIN RSA " + "PRIVATE " + "KEY-----",
        "AKIA" + "E" * 16,
        "hv" + "s." + "F" * 24,
        '"credential_' + 'secret": "' + "G" * 20 + '"',
        "Authorization: " + "Bearer " + "H" * 30,
    ]
    for s in shapes:
        assert salvage.refusal("1\t0\tf\n", f"+++ b/f\n+value = {s}\n") == "secret", s


def test_a_removed_secret_is_not_a_reason_to_refuse():
    diff = "--- a/f\n+++ b/f\n-old = " + "gh" + "p_" + "A" * 36 + "\n+old = (from the environment)\n"
    assert salvage.refusal("1\t1\tf\n", diff) is None


def test_ordinary_text_passes():
    assert salvage.refusal("2\t0\tREADME.md\n", "+++ b/README.md\n+Hello\n+ghost_town is not a token\n") is None
