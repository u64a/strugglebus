"""Why a Copilot worker failed at once (workerhost/enginefail.py; B-89, prox-manager #humans-work 30435)."""
from workerhost import enginefail

# What the Surface's worker log and Copilot's process log said on 30 Nov 2026 (seq 30421, 30425).
WORKER_LOG = 'Execution failed: Model "claude-opus-5.5" is not available.\n\nChanges    +0 -0\nAI Credits 0 (5s)\n'
COPILOT_LOG = ('[WARNING] [rust:standalone_host::standalone::lifecycle] failed to load the SDK session model catalog '
               '{"error":"GenericFailure, Session was not created with authentication info"}\n')


def test_the_catalog_warning_alone_is_not_a_sign_in_failure():
    """These two lines are in healthy sessions too. On 2 Dec the test VM's Copilot worked (Darkstar's tasks finished
    there) yet a task for a model it doesn't offer logged exactly this and was taken as signed out, blocking Copilot
    on the host. Alone they say only that this one model was refused."""
    assert enginefail.classify(WORKER_LOG, COPILOT_LOG) == ("engine-model", "claude-opus-5.5")
    policy = "[INFO] [managedSettings] server policy fetch skipped: no authenticated GitHub host available\n"
    assert enginefail.classify('Execution failed: Model "gpt-5.5" is not available.\n', COPILOT_LOG + policy) == (
        "engine-model", "gpt-5.5")


def test_not_signed_in_is_a_sign_in_failure_naming_the_model():
    told = "Saved sign-in could not be read from credential storage.\n"
    assert enginefail.classify(WORKER_LOG + told, COPILOT_LOG) == ("engine-sign-in", "claude-opus-5.5")


def test_the_worker_log_alone_can_say_it_too():
    printed = "Saved sign-in could not be read from credential storage.\nTo authenticate, you can use any of the following methods:\n"
    assert enginefail.classify(printed) == ("engine-sign-in", None)


def test_one_refused_model_without_an_auth_failure_is_only_that_model():
    """prox-manager 30435: a single unsupported model must not mark the whole engine signed out."""
    assert enginefail.classify('Execution failed: Model "gpt-9" is not available.\n', "all good\n") == (
        "engine-model", "gpt-9")


def test_any_other_failure_is_not_named():
    assert enginefail.classify("error: tests failed\n", "") is None


def test_a_model_name_is_only_ever_a_plain_identifier():
    assert enginefail.classify('Model "x; rm -rf /" is not available.\n') is None
