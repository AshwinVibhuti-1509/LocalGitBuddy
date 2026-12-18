"""Deterministic, changed-line-focused Python and C/C++ pattern analysis."""
import ast
import re
from collections import Counter
from bisect import bisect_left

from .privacy import secret_indicators

SEVERITIES = ('critical', 'high', 'medium', 'low', 'informational')
CATEGORIES = ('correctness', 'security', 'reliability', 'performance',
              'maintainability', 'style', 'testing', 'other')


def _finding(file, line, rule, severity, category, issue, evidence, suggestion):
    return {'file': file.entry.path, 'line_start': line, 'line_end': line,
            'severity': severity, 'category': category, 'issue': issue,
            'evidence': evidence, 'suggestion': suggestion, 'source': 'static',
            'verification_status': 'pattern_detected',
            'location_status': 'validated_added_lines', 'rule': rule}


def _zero(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        node = node.operand
    return (isinstance(node, ast.Constant) and type(node.value) in (int, float, complex)
            and node.value == 0)


def python_findings(file):
    """Inspect AST only; no imports or execution of analyzed code."""
    if re.search(r'\r(?!\n)', file.source):
        # Python treats lone CR as a newline but Git does not; do not misanchor.
        raise ValueError('Unsupported line ending for AST locations.')
    tree = ast.parse(file.source, filename='<staged source>')
    changed = file.added_lines
    result = []

    def add(node, rule, severity, category, issue, evidence, suggestion, *, first_only=False):
        start = node.lineno
        end = start if first_only else getattr(node, 'end_lineno', None) or start
        index = bisect_left(changed, start)
        if index < len(changed) and changed[index] <= end:
            anchor = changed[index]
            result.append(_finding(file, anchor, rule, severity, category, issue, evidence, suggestion))

    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and _zero(node.right):
            add(node, 'python.literal-zero-divisor', 'high', 'correctness',
                'Literal zero divisor', 'AST contains division or remainder with a literal zero operand.',
                'Use a nonzero divisor or handle the zero case explicitly.')
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            add(node, 'python.bare-except', 'medium', 'reliability', 'Bare exception handler',
                'AST contains an exception handler without an exception type.',
                'Catch the specific exception types the operation can handle.', first_only=True)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            defaults = node.args.defaults + [d for d in node.args.kw_defaults if d is not None]
            for default in defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
                    add(default, 'python.mutable-default', 'medium', 'correctness', 'Mutable default argument',
                        'A mutable literal or comprehension is evaluated as a function default.',
                        'Use an immutable sentinel and construct a new value for each call.')
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('eval', 'exec'):
            add(node, 'python.dynamic-execution', 'medium', 'security', 'Potential dynamic code execution',
                'AST contains a direct call named eval or exec; binding and data flow are not established.',
                'Avoid evaluating untrusted data; use a dedicated parser or explicit operation.')
        # Direct siblings after a Return in any statement suite are unreachable
        # if the return is executed. No control-flow inference across branches.
        for _, value in ast.iter_fields(node):
            if not isinstance(value, list):
                continue
            returned = False
            for statement in value:
                if not isinstance(statement, ast.stmt):
                    continue
                if returned:
                    add(statement, 'python.after-return', 'low', 'maintainability', 'Statement after unconditional return',
                        'A direct sibling statement follows a return in the same suite.',
                        'Remove or move the unreachable statement.', first_only=True)
                if isinstance(statement, ast.Return):
                    returned = True
    return result


_RAW_START = re.compile(r'(?:u8|u|U|L)?R"([^\s()\\]{0,16})\(')
# Exclude decimals, exponents, digit separators, nonzero base-prefixed literals.
_ZERO_DIV = re.compile(r'(?<![/])/(?![/=])\s*0(?:[uUlL]{0,3})(?![\w.\'])')
_C_CALL = re.compile(r'\b(gets|strcpy|strcat|sprintf|vsprintf|memcpy)\s*\(')


def mask_cpp(text):
    """Mask comments, strings/chars, raw strings and preprocessor lines.

    Preserve LF positions. This is intentionally not a preprocessor, tokenizer
    for every C++ dialect, or a compiler. Malformed literals mask conservatively.
    """
    out = []
    n = len(text)
    i = 0
    line_start = True

    def blank(segment):
        return ''.join('\n' if c == '\n' else ' ' for c in segment)

    def end_line(start):
        # A backslash-newline extends a comment or directive to the next line.
        while True:
            j = text.find('\n', start)
            if j < 0:
                return n
            if not text[start:j].rstrip('\r').endswith('\\'):
                return j
            start = j + 1

    while i < n:
        c = text[i]
        end = None
        if text.startswith('//', i) or (line_start and c == '#'):
            end = end_line(i)
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            end = n if j < 0 else j + 2
        elif c in 'uULR':
            raw = _RAW_START.match(text, i)
            if raw:
                terminator = ')' + raw.group(1) + '"'
                j = text.find(terminator, raw.end())
                end = n if j < 0 else j + len(terminator)
        if end is None and c in ('"', "'"):
            # Digit separators are not character literals.
            if not (c == "'" and i > 0 and i + 1 < n and text[i-1].isdigit() and text[i+1].isalnum()):
                j = i + 1
                while j < n:
                    if text[j] == '\\':
                        j += 2
                    elif text[j] == c:
                        j += 1
                        break
                    elif text[j] == '\n':
                        break
                    else:
                        j += 1
                end = min(j, n)
        if end is not None and end > i:
            segment = text[i:end]
            out.append(blank(segment))
            if '\n' in segment:
                line_start = True
            i = end
            continue
        out.append(c)
        if c == '\n':
            line_start = True
        elif c not in ' \t\r\v\f':
            line_start = False
        i += 1
    return ''.join(out)


def cpp_findings(file):
    masked = mask_cpp(file.source)
    changed = set(file.added_lines)
    result = []
    # Precompute line offsets to keep scans near linear in file size.
    newlines = [i for i, c in enumerate(masked) if c == '\n']

    def anchor(match):
        start = bisect_left(newlines, match.start()) + 1
        end = bisect_left(newlines, match.end() - 1) + 1
        return next((i for i in range(start, end + 1) if i in changed), None)

    for match in _ZERO_DIV.finditer(masked):
        line = anchor(match)
        if line is not None:
            result.append(_finding(file, line, 'cpp.literal-zero-divisor', 'high', 'correctness',
                'Potential literal zero divisor', 'Lexical pattern contains division by the integer token zero.',
                'Check the divisor and handle zero before division.'))
    for match in _C_CALL.finditer(masked):
        line = anchor(match)
        if line is not None:
            name = match.group(1)
            result.append(_finding(file, line, 'cpp.buffer-operation.' + name, 'medium' if name != 'memcpy' else 'low',
                'security', 'Potential unsafe buffer operation: ' + name,
                'Recognizable call-like token; buffer sizes, binding and reachability are not established.',
                'Check bounds and use an appropriate size-aware interface.'))
    return result


def snapshot_indicators(snapshot):
    # Scan the exact prompt patch (including removed/context lines), then new
    # source blobs, even where the credential is outside the patch context.
    indicators = set(secret_indicators(snapshot.patch))
    for file in snapshot.files:
        if file.source is not None:
            indicators.update(secret_indicators(file.source))
    return sorted(indicators)


def summarize(snapshot):
    """No source or credential values in summary; paths are display data."""
    files = [{'file': f.entry.path, 'status': f.entry.status,
              'language': f.language, 'added': len(f.added_lines),
              'removed': f.removed_count, 'old_mode': f.entry.old_mode,
              'new_mode': f.entry.new_mode} for f in snapshot.files]
    return {'files': files, 'file_count': len(files),
            'added': sum(f['added'] for f in files), 'removed': sum(f['removed'] for f in files),
            'languages': dict(Counter(f['language'] for f in files)),
            'secret_indicators': snapshot_indicators(snapshot)}


def analyze(snapshot):
    """Return findings and coverage; parse failure is not a clean analysis."""
    findings = []
    coverage = []
    for file in snapshot.files:
        state = 'not_applicable'
        reason = 'Only added/modified regular Python and C/C++ source lines are analyzed.'
        if file.source is not None and file.language in ('python', 'cpp') and file.added_lines:
            try:
                findings.extend(python_findings(file) if file.language == 'python' else cpp_findings(file))
                state, reason = 'analyzed', 'Changed-line pattern checks completed.'
            except (SyntaxError, ValueError, RecursionError, OverflowError):
                state, reason = 'unavailable', 'Staged source could not be parsed by the supported analyzer.'
        coverage.append({'file': file.entry.path, 'status': state, 'reason': reason})
    status = ('partial' if any(row['status'] == 'unavailable' for row in coverage) else
              'complete' if any(row['status'] == 'analyzed' for row in coverage) else 'not_applicable')
    return findings, {'status': status, 'coverage': coverage}
