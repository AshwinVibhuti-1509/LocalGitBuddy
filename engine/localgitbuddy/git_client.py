"""Read staged changes from an ordinary local Git working tree without writes."""
import os
import subprocess

GIT_TIMEOUT_SECONDS = 30.0
MAX_STAGED_DIFF_BYTES = 256 * 1024

_GIT = ("git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false")
_DIFF = ("diff", "--cached", "--patch", "--no-ext-diff", "--no-textconv",
         "--no-color", "--no-relative", "--submodule=short", "--ignore-submodules=dirty",
         "--no-renames", "--word-diff=none", "--line-prefix=",
         "--output-indicator-new=+", "--output-indicator-old=-",
         "--output-indicator-context= ", "--")
_UNMERGED = ("ls-files", "--unmerged", "--full-name", "-z", "--", ":/")


class GitClientError(RuntimeError):
    """Base class for sanitized Git failures."""


class GitUnavailableError(GitClientError):
    """Git executable could not be found."""


class GitRepositoryError(GitClientError):
    """An accessible working tree could not be established."""


class GitTimeoutError(GitClientError):
    """A Git subprocess exceeded its timeout."""


class GitCommandError(GitClientError):
    """A Git subprocess failed."""


class GitDiffSizeError(GitClientError):
    """The captured staged diff exceeds the accepted byte limit."""


class GitDiffEncodingError(GitClientError):
    """The staged diff is not valid UTF-8."""


class GitUnmergedIndexError(GitClientError):
    """The index contains unresolved merge entries."""


class GitIncompletePatchError(GitClientError):
    """Git omitted file contents from the staged patch."""


def _run(args, cwd):
    env = os.environ.copy()
    # Disallow Git transports even on versions that lack GIT_NO_LAZY_FETCH.
    # These controls are not a sandbox for hostile repositories/configuration.
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               LC_ALL="C", LANGUAGE="C")
    try:
        return subprocess.run([*_GIT, *args], cwd=cwd, env=env, shell=False,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=GIT_TIMEOUT_SECONDS)
    except FileNotFoundError:
        raise GitUnavailableError("Git executable or working directory is unavailable.") from None
    except subprocess.TimeoutExpired:
        raise GitTimeoutError("Git operation timed out.") from None
    except (OSError, subprocess.SubprocessError):
        raise GitCommandError("Git operation could not be executed.") from None


def get_staged_diff(*, cwd=None, max_bytes=MAX_STAGED_DIFF_BYTES) -> str:
    """Return a whole-repository staged patch, or '' when no patch exists.

    Each subprocess has a 30-second timeout. Capture precedes the byte-size
    check; the accepted size is not a subprocess memory bound. Invalid UTF-8
    is rejected, never replaced. Unmerged entries and binary summaries are
    rejected before inference. The separate Git commands are not atomic.
    """
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 0:
        raise GitDiffSizeError("Invalid staged-diff size limit.")
    repo = _run(("rev-parse", "--is-inside-work-tree"), cwd)
    if repo.returncode != 0 or repo.stdout.strip() != b"true":
        raise GitRepositoryError("Not inside an accessible Git working tree.")
    # A top-level pathspec covers conflicts outside the current subdirectory.
    unmerged = _run(_UNMERGED, cwd)
    if unmerged.returncode != 0:
        raise GitCommandError("Could not validate staged Git index state.")
    if unmerged.stdout:
        raise GitUnmergedIndexError("Unresolved Git index entries; resolve conflicts manually.")
    result = _run(_DIFF, cwd)
    if result.returncode != 0:
        raise GitCommandError("Could not retrieve staged Git changes.")
    if len(result.stdout) > max_bytes:
        raise GitDiffSizeError("Staged diff exceeds the accepted size limit.")
    try:
        diff = result.stdout.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise GitDiffEncodingError("Staged diff is not valid UTF-8.") from None

    # A conflict may appear after preflight if another process edits the
    # index. Reject the visible diagnostic too, without claiming atomicity.
    # Locale and hunk indicators are pinned so source lines cannot be
    # mistaken for these unprefixed Git diagnostics.
    lines = diff.split("\n")
    if any(line.startswith("* Unmerged path ") for line in lines):
        raise GitUnmergedIndexError("Unresolved Git index entries; resolve conflicts manually.")
    # An attribute may also force a NUL-containing blob into a text patch.
    if "\x00" in diff or any(line.startswith("Binary files ") and line.endswith(" differ")
                             for line in lines):
        raise GitIncompletePatchError("Staged patch contains unsupported binary content or omits file contents.")
    return diff
