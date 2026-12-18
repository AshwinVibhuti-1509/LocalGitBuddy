"""Read-only enhanced snapshot, verified unified hunks and exact index blobs.

The legacy Git client retains its original interface. This module uses its
subprocess restrictions and acceptance policy; no working-tree file reads.
"""
from dataclasses import dataclass
import re
import hashlib
from typing import Optional, Tuple

from . import git_client as git
from .ollama_client import _valid_display_text
from .privacy import secret_indicators, SensitiveContentError

MAX_FILES = 64
MAX_BLOB_BYTES = 512 * 1024
MAX_TOTAL_BLOB_BYTES = 2 * 1024 * 1024
_RAW = ('diff', '--cached', '--raw', '-z', '--no-abbrev', '--no-renames',
        '--no-ext-diff', '--no-textconv', '--no-relative', '--ignore-submodules=dirty', '--')
_OID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
_HEADER = re.compile(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?\Z')
_MODES = {'000000', '100644', '100755', '120000', '160000'}


class StagedCoverageError(git.GitClientError):
    """Enhanced analysis cannot establish complete accepted patch coverage."""


def _fail():
    raise StagedCoverageError('Enhanced staged snapshot is unsupported or inconsistent.')


def _run(args, cwd):
    result = git._run(("--no-replace-objects", *args), cwd)
    if result.returncode != 0:
        _fail()
    return result.stdout


def _decode(raw):
    try:
        return raw.decode('utf-8', 'strict')
    except UnicodeDecodeError:
        raise git.GitDiffEncodingError('Staged content is not valid UTF-8.') from None


def _safe_path(path):
    return (_valid_display_text(path) and not path.startswith('/') and
            all(part not in ('', '.', '..') for part in path.split('/')))


@dataclass(frozen=True)
class Entry:
    path: str
    status: str
    old_mode: str
    new_mode: str
    old_oid: str
    new_oid: str


@dataclass(frozen=True)
class StagedFile:
    entry: Entry
    source: Optional[str]
    added_lines: Tuple[int, ...]
    removed_count: int
    language: str
    patch: str


@dataclass(frozen=True)
class Snapshot:
    patch: str
    files: Tuple[StagedFile, ...]


def parse_raw(raw):
    """Only A/M/D/T entries with exact object IDs and literal UTF-8 paths."""
    if not raw:
        return ()
    if len(raw) > git.MAX_STAGED_DIFF_BYTES or not raw.endswith(b'\0'):
        _fail()
    fields = raw[:-1].split(b'\0')
    if len(fields) % 2 or len(fields) // 2 > MAX_FILES:
        _fail()
    entries = []
    seen = set()
    for i in range(0, len(fields), 2):
        parts = _decode(fields[i]).split(' ')
        if len(parts) != 5 or not parts[0].startswith(':'):
            _fail()
        old, new, old_id, new_id, status = parts[0][1:], *parts[1:]
        path = _decode(fields[i + 1])
        if (old not in _MODES or new not in _MODES or status not in ('A', 'M', 'D', 'T')
                or not _OID.fullmatch(old_id) or not _OID.fullmatch(new_id)
                or len(old_id) != len(new_id) or not _safe_path(path) or path in seen
                or (old == '000000') != (not old_id.strip('0'))
                or (new == '000000') != (not new_id.strip('0'))
                or (status == 'A') != (old == '000000')
                or (status == 'D') != (new == '000000')):
            _fail()
        seen.add(path)
        entries.append(Entry(path, status, old, new, old_id, new_id))
    return tuple(entries)


def _source_lines(text):
    # Git line numbers are LF-based (not Unicode splitlines semantics).
    chunks = text.split('\n')
    return [line + '\n' for line in chunks[:-1]] + ([chunks[-1]] if chunks[-1] else [])


def parse_hunks(patch, old_text, new_text):
    """Validate complete old/new transformation and return exact added positions.

    A single literal-path patch may have multiple hunks. Metadata-only patches
    must have identical old/new content. Reject unrecognized patch records.
    """
    if not patch.startswith('diff --git ') or not patch.endswith('\n'):
        _fail()
    old, new = _source_lines(old_text), _source_lines(new_text)
    records = patch[:-1].split('\n')
    if sum(line.startswith('diff --git ') for line in records) != 1:
        _fail()
    allowed_headers = ('diff --git ', 'old mode ', 'new mode ', 'new file mode ',
                       'deleted file mode ', 'index ', '--- ', '+++ ')
    oi = ni = removed = 0
    added = []
    i = 0
    while i < len(records) and not records[i].startswith('@@'):
        if not records[i].startswith(allowed_headers):
            _fail()
        i += 1
    while i < len(records):
        match = _HEADER.fullmatch(records[i])
        if match is None:
            _fail()
        a, ac, b, bc = match.groups()
        try:
            a, ac, b, bc = int(a), int(ac or '1'), int(b), int(bc or '1')
        except ValueError:
            _fail()
        x, y = a - 1 if ac else a, b - 1 if bc else b
        if (not oi <= x <= len(old) or not ni <= y <= len(new) or
                ac > len(old) - x or bc > len(new) - y or old[oi:x] != new[ni:y]):
            _fail()
        oi, ni = x, y
        i += 1
        while i < len(records) and not records[i].startswith('@@'):
            line = records[i]
            if not line or line[0] not in ' +-':
                _fail()
            prefix, content = line[0], line[1:] + '\n'
            i += 1
            if i < len(records) and records[i] == '\\ No newline at end of file':
                content = content[:-1]
                i += 1
            if prefix in ' -':
                if oi >= x + ac or old[oi] != content:
                    _fail()
                oi += 1
            if prefix in ' +':
                if ni >= y + bc or new[ni] != content:
                    _fail()
                ni += 1
            if prefix == '+':
                added.append(ni)
            elif prefix == '-':
                removed += 1
        if oi != x + ac or ni != y + bc:
            _fail()
    if old[oi:] != new[ni:]:
        _fail()
    return tuple(added), removed


def language_for(path):
    lower = path.lower()
    if lower.endswith(('.py', '.pyw')):
        return 'python'
    if lower.endswith(('.cpp', '.cc', '.cxx', '.hpp', '.hh', '.hxx', '.h', '.c', '.c++')):
        return 'cpp'
    if lower.endswith(('.md', '.rst', '.txt')):
        return 'documentation'
    return 'other'


def read_snapshot(*, cwd=None):
    """Capture enhanced review input, rejecting unverifiable or oversized data.

    Per-object and aggregate acceptance limits; Git capture is not a hard
    memory bound. Recheck raw index metadata and legacy patch at the end.
    Concurrent edits cannot be ruled out atomically, including ABA changes.
    """
    original = git.get_staged_diff(cwd=cwd)
    raw = _run(_RAW, cwd)
    entries = parse_raw(raw)
    if bool(original) != bool(entries):
        _fail()
    cache = {}
    total = 0

    def blob(oid, mode):
        nonlocal total
        if mode == '000000':
            return ''
        if mode == '160000':
            # Gitlinks cannot be analyzed as file blobs in this repository.
            _fail()
        if oid in cache:
            return cache[oid]
        size = _run(('cat-file', '-s', oid), cwd).strip()
        if not re.fullmatch(rb'[0-9]{1,20}', size):
            _fail()
        length = int(size)
        if length > MAX_BLOB_BYTES or total + length > MAX_TOTAL_BLOB_BYTES:
            raise git.GitDiffSizeError('Enhanced staged blob size limit exceeded.')
        data = _run(('cat-file', 'blob', oid), cwd)
        if len(data) != length:
            _fail()
        # An immutable object ID must identify these exact bytes; no replacement refs.
        algorithm = 'sha1' if len(oid) == 40 else 'sha256'
        object_hash = hashlib.new(algorithm, ('blob %d\0' % length).encode('ascii'))
        object_hash.update(data)
        if object_hash.hexdigest() != oid:
            _fail()
        if b'\0' in data:
            raise git.GitIncompletePatchError('Staged blob has unsupported binary content.')
        text = _decode(data)
        cache[oid] = text
        total += length
        return text

    files = []
    patch_size = 0
    for entry in entries:
        if secret_indicators(entry.path):
            raise SensitiveContentError("Potential credential in staged path; inference withheld.")
        old = blob(entry.old_oid, entry.old_mode)
        new = blob(entry.new_oid, entry.new_mode)
        # Pathspec is literal and rooted, never a shell argument or work-tree path.
        # Pin context formatting, prefixes and patch markers; suppress helpers.
        args = ('-c', 'diff.suppressBlankEmpty=false', *git._DIFF[:-1],
                '--src-prefix=a/', '--dst-prefix=b/', '--full-index', '--',
                ':(top,literal)' + entry.path,
                ':(top,literal,exclude)' + entry.path + '/')
        raw_patch = _run(args, cwd)
        patch_size += len(raw_patch)
        if patch_size > git.MAX_STAGED_DIFF_BYTES:
            raise git.GitDiffSizeError('Enhanced staged patch size limit exceeded.')
        patch = _decode(raw_patch)
        added, removed = parse_hunks(patch, old, new)
        source = new if entry.new_mode in ('100644', '100755') else None
        language = (language_for(entry.path) if source is not None or
                    (entry.new_mode == '000000' and entry.old_mode in ('100644', '100755'))
                    else 'metadata')
        files.append(StagedFile(entry, source, added, removed, language, patch))
    if raw != _run(_RAW, cwd) or original != git.get_staged_diff(cwd=cwd):
        _fail()
    return Snapshot(''.join(file.patch for file in files), tuple(files))
