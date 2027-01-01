# Copyright (c) Microsoft Corporation. All rights reserved.
# Licensed under the MIT License.
"""Tests for formatting work done progress over LSP."""

import asyncio
import copy
import queue
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import lsp_server
import pytest
from lsprotocol import types as lsp
from pygls.workspace import TextDocument

from .lsp_test_client import defaults, session, utils


def _format(ls_session, uri, method="formatting", token=None):
    params = {
        "textDocument": {"uri": uri},
        "options": {"tabSize": 4, "insertSpaces": True},
    }
    line_range = {
        "start": {"line": 0, "character": 0},
        "end": {"line": 0, "character": 7},
    }
    if method == "range_formatting":
        params["range"] = line_range
    elif method == "ranges_formatting":
        params["ranges"] = [line_range]
    if token is not None:
        params["workDoneToken"] = token
    return getattr(ls_session, f"text_document_{method}")(params)


@pytest.mark.parametrize(
    "method", ["formatting", "range_formatting", "ranges_formatting"]
)
@pytest.mark.parametrize("token", [None, 0])
def test_formatting_progress(tmp_path, method, token):
    """All formatting requests support client and server initiated progress."""
    document = tmp_path / "sample.py"
    document.write_text("value=1\n", encoding="utf-8")
    uri = utils.as_uri(document)
    progress = queue.Queue()
    created = []
    capabilities = []

    with session.LspSession() as ls_session:
        ls_session.set_notification_callback(session.PROGRESS, progress.put)
        ls_session.set_notification_callback(
            session.WINDOW_WORK_DONE_PROGRESS_CREATE, created.append
        )
        ls_session.initialize(process_server_capabilities=capabilities.append)
        ls_session.notify_did_open(
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": "python",
                    "version": 1,
                    "text": "value=1\n",
                }
            }
        )
        edits = _format(ls_session, uri, method, token)
        notifications = [progress.get(timeout=5) for _ in range(2)]

    assert (
        utils.apply_text_edits("value=1\n", utils.destructure_text_edits(edits))
        == "value = 1\n"
    )
    by_kind = {item["value"]["kind"]: item for item in notifications}
    assert set(by_kind) == {"begin", "end"}
    actual_token = by_kind["begin"]["token"]
    assert by_kind["end"]["token"] == actual_token
    assert by_kind["begin"]["value"]["title"] == "Black Formatter"
    assert by_kind["begin"]["value"]["cancellable"] is False
    if token is None:
        assert created == [{"token": actual_token}]
    else:
        assert actual_token == token
        assert created == []
    server_capabilities = capabilities[0]["capabilities"]
    assert server_capabilities["documentFormattingProvider"]["workDoneProgress"]
    assert server_capabilities["documentRangeFormattingProvider"]["workDoneProgress"]


@pytest.mark.parametrize("support", [False, None, "reject"])
def test_formatting_without_progress(tmp_path, support):
    """Unsupported or rejected progress must not prevent formatting."""
    document = tmp_path / "sample.py"
    uri = utils.as_uri(document)
    init_params = copy.deepcopy(defaults.VSCODE_DEFAULT_INITIALIZE)
    init_params["capabilities"].pop("window", None)
    if support is not None:
        init_params["capabilities"]["window"] = {"workDoneProgress": bool(support)}
    progress = queue.Queue()
    created = []

    def reject_progress(params):
        created.append(params)
        raise RuntimeError("Progress unavailable")

    with session.LspSession() as ls_session:
        ls_session.set_notification_callback(session.PROGRESS, progress.put)
        ls_session.set_notification_callback(
            session.WINDOW_WORK_DONE_PROGRESS_CREATE, reject_progress
        )
        ls_session.initialize(init_params)
        ls_session.notify_did_open(
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": "python",
                    "version": 1,
                    "text": "value=1\n",
                }
            }
        )
        edits = _format(ls_session, uri)

    assert (
        utils.apply_text_edits("value=1\n", utils.destructure_text_edits(edits))
        == "value = 1\n"
    )
    assert progress.empty()
    assert bool(created) == (support == "reject")


def test_progress_begins_before_formatter_finishes(tmp_path):
    """A formatter waiting for the begin notification must be able to finish."""
    release = tmp_path / "release"
    formatter = tmp_path / "formatter.py"
    formatter.write_text(
        "import pathlib, sys, time\n"
        "if '--version' in sys.argv:\n"
        "    print('black, 26.10.1')\n"
        "    sys.exit(0)\n"
        f"release = pathlib.Path({str(release)!r})\n"
        "deadline = time.monotonic() + 5\n"
        "while not release.exists():\n"
        "    if time.monotonic() > deadline:\n"
        "        sys.exit(1)\n"
        "    time.sleep(0.01)\n"
        "sys.stdout.write('value = 1\\n')\n",
        encoding="utf-8",
    )
    init_params = copy.deepcopy(defaults.VSCODE_DEFAULT_INITIALIZE)
    init_params["initializationOptions"]["settings"][0]["path"] = [
        sys.executable,
        str(formatter),
    ]
    uri = utils.as_uri(tmp_path / "sample.py")

    def on_progress(params):
        if params["value"]["kind"] == "begin":
            release.touch()

    with session.LspSession() as ls_session:
        ls_session.set_notification_callback(session.PROGRESS, on_progress)
        ls_session.initialize(init_params)
        ls_session.notify_did_open(
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": "python",
                    "version": 1,
                    "text": "value=1\n",
                }
            }
        )
        edits = _format(ls_session, uri)

    assert release.exists()
    assert (
        utils.apply_text_edits("value=1\n", utils.destructure_text_edits(edits))
        == "value = 1\n"
    )


@pytest.mark.parametrize(
    "error",
    [
        None,
        TimeoutError(),
        subprocess.TimeoutExpired("black", 120),
        RuntimeError("formatter failed"),
    ],
)
def test_progress_ends_on_empty_result_or_error(error):
    """End progress and release its token even when formatting does not succeed."""
    server = MagicMock()
    server.work_done_progress.create_async = AsyncMock()
    server.work_done_progress.tokens = {0: object()}
    document = TextDocument("file:///sample.py", "value=1\n")
    with patch.object(lsp_server, "LSP_SERVER", server), patch.object(
        lsp_server, "_run_tool_on_document", return_value=None, side_effect=error
    ):
        if not isinstance(error, RuntimeError):
            assert (
                asyncio.run(lsp_server._formatting_with_progress(document, 0)) is None
            )
        else:
            with pytest.raises(type(error)):
                asyncio.run(lsp_server._formatting_with_progress(document, 0))

    server.work_done_progress.create_async.assert_not_called()
    server.work_done_progress.begin.assert_called_once()
    server.work_done_progress.end.assert_called_once_with(0, lsp.WorkDoneProgressEnd())
    assert not server.work_done_progress.tokens
