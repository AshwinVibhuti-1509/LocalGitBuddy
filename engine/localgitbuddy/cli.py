"""Read-only command-line entry point for LocalGitBuddy."""
import argparse
import json
import sys
import unicodedata

from .git_client import (GitClientError, GitUnavailableError, GitRepositoryError,
                         GitTimeoutError, GitDiffSizeError, GitDiffEncodingError,
                         GitUnmergedIndexError, GitIncompletePatchError,
                         get_staged_diff)
from .ollama_client import (OllamaTransportError, OllamaUnavailableError,
                            OllamaTimeoutError, OllamaHTTPStatusError,
                            OllamaInvalidResponseError, OllamaInputError,
                            OllamaGeneratedResponseError, get_commit_messages,
                            run_code_review)

from .staged import StagedCoverageError, read_snapshot
from .privacy import SensitiveContentError
from .analysis import summarize
from . import intelligence

DEFAULT_MODEL = "codellama"


def _emit(text, stream=None):
    """Preserve Unicode where supported; escape unencodable characters."""
    if stream is None:
        stream = sys.stdout
    encoding = getattr(stream, "encoding", None)
    if encoding:
        text = text.encode(encoding, errors="backslashreplace").decode(encoding)
    try:
        print(text, file=stream)
    except UnicodeEncodeError:
        print(text.encode("ascii", errors="backslashreplace").decode("ascii"), file=stream)


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may include arbitrary user-supplied arguments in its message.
        self.print_usage(sys.stderr)
        self.exit(2, "gitbuddy: invalid arguments; see --help.\n")


def _model_name(value):
    if not value.strip() or any(unicodedata.category(c) in
                                ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value):
        raise argparse.ArgumentTypeError("Invalid model name.")
    # Marks and known visually blank fillers cannot establish a model name.
    if not any(unicodedata.category(c)[0] in "LNPS" and c not in
               "\u115f\u1160\u2800\u3164\uffa0" for c in value):
        raise argparse.ArgumentTypeError("Invalid model name.")
    return value


def _build_parser():
    parser = _ArgumentParser(prog="gitbuddy", allow_abbrev=False,
                             description="Read-only local Git AI assistant powered by Ollama")
    parser.add_argument("--model", type=_model_name, default=DEFAULT_MODEL,
                        help="Ollama model (default: codellama)")
    subparsers = parser.add_subparsers(dest="command")
    for name, help_text, func in (
        ("commit", "Generate commit suggestions without committing", run_commit),
        ("review", "Review staged changes without modifying the repository", run_review),
    ):
        sub = subparsers.add_parser(name, help=help_text, allow_abbrev=False)
        sub.add_argument("--model", type=_model_name, dest="sub_model",
                         default=argparse.SUPPRESS, metavar="MODEL",
                         help="Ollama model (overrides global --model)")
        sub.add_argument('--format', dest='output_format', choices=('text', 'json'), default='text',
                         help='JSON selects the enhanced versioned interface')
        if name == 'commit':
            sub.add_argument('--structured', action='store_true', help='Rank context-aware structured suggestions')
        else:
            sub.add_argument('--mode', choices=('static', 'ai', 'hybrid'),
                             help='Enhanced review: hybrid recommended; static requires no Ollama')
        sub.set_defaults(func=func)
    summary = subparsers.add_parser('summary', help='Summarize staged changes without Ollama', allow_abbrev=False)
    summary.add_argument('--format', dest='output_format', choices=('text', 'json'), default='text')
    return parser


def _operational_message(error):
    # Use fixed summaries even for known exception classes: never display
    # arbitrary exception arguments or underlying stderr/model text.
    for kind, message in (
        (GitUnavailableError, "Git executable or working directory is unavailable."),
        (GitRepositoryError, "Not inside an accessible Git working tree."),
        (GitTimeoutError, "Git operation timed out."),
        (GitDiffSizeError, "Staged diff exceeds the accepted size limit or the limit is invalid."),
        (GitDiffEncodingError, "Staged diff is not valid UTF-8."),
        (GitUnmergedIndexError, "Unresolved Git index entries; resolve conflicts manually."),
        (GitIncompletePatchError, "Staged patch contains unsupported binary content or omits file contents; complete source coverage is unavailable."),
        (StagedCoverageError, "Enhanced staged source coverage is unavailable or inconsistent."),
        (GitClientError, "Could not retrieve staged Git changes."),
        (SensitiveContentError, "Potential credential detected; inference withheld."),
        (OllamaUnavailableError, "Local Ollama server is unavailable."),
        (OllamaTimeoutError, "Local Ollama operation timed out."),
        (OllamaHTTPStatusError, "Ollama returned an HTTP error; check the local server and model."),
        (OllamaInvalidResponseError, "Ollama returned an invalid HTTP response."),
        (OllamaTransportError, "Local Ollama communication failed."),
        (OllamaInputError, "Staged input is unsupported."),
        (OllamaGeneratedResponseError, "Model output failed response validation."),
    ):
        if isinstance(error, kind):
            return message
    return "Unexpected operational failure."


def main(argv=None) -> int:
    """Return 0 success, 1 potential findings, 2 usage, 3 failure, 130 interrupt."""
    args = None
    try:
        parser = _build_parser()
        try:
            args = parser.parse_args(argv)
        except SystemExit as exc:
            # Preserve argparse's conventional help/usage output and status.
            return exc.code
        if not args.command:
            parser.print_help()
            return 0
        model = getattr(args, "sub_model", args.model)
        if args.command == 'summary':
            return _summary(args.output_format)
        if args.command == 'commit' and (args.structured or args.output_format == 'json'):
            return _structured_commit(model, args.output_format)
        if args.command == 'review' and (args.mode or args.output_format == 'json'):
            return _enhanced_review(model, args.mode or 'hybrid', args.output_format)
        return args.func(model)
    except KeyboardInterrupt:
        _emit("Operation interrupted.", sys.stderr)
        return 130
    except Exception as exc:
        message = _operational_message(exc)
        if args is not None and getattr(args, 'output_format', None) == 'json':
            _json({'schema_version': intelligence.SCHEMA_VERSION, 'status': 'error', 'error': message})
        else:
            _emit("Error: " + message, sys.stderr)
        return 3


def run_commit(model):
    """Display validated suggestions only; never apply them."""
    staged_diff = get_staged_diff()
    if not staged_diff.strip():
        _emit("No staged changes. No suggestions generated.")
        return 0
    suggestions = get_commit_messages(staged_diff, model=model)
    for index, suggestion in enumerate(suggestions, start=1):
        _emit(f'{index}. {suggestion["type"]}: {suggestion["msg"]}')
    return 0


def run_review(model):
    """Display potential findings, distinguishing clean review from failure."""
    staged_diff = get_staged_diff()
    if not staged_diff.strip():
        _emit("No staged changes. No review performed.")
        return 0
    findings = run_code_review(staged_diff, model=model)
    if not findings:
        _emit("Review completed: no potential findings reported. This does not guarantee bug-free code.")
        return 0
    _emit("Review completed: potential findings (not confirmed defects):")
    for finding in findings:
        _emit(f"- {finding}")
    return 1


def _json(value):
    # ASCII escapes keep JSON valid even on restricted Windows code pages.
    _emit(json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2))


def _structured_commit(model, output_format):
    snapshot = read_snapshot()
    suggestions = intelligence.get_commit_suggestions_v2(snapshot, model) if snapshot.files else []
    if output_format == 'json':
        _json({'schema_version': intelligence.SCHEMA_VERSION,
               'status': 'complete' if snapshot.files else 'no_changes',
               'suggestions': suggestions})
    elif not snapshot.files:
        _emit('No staged changes. No suggestions generated.')
    else:
        for suggestion in suggestions:
            scope = '(' + suggestion['scope'] + ')' if suggestion['scope'] is not None else ''
            _emit(f"{suggestion['rank']}. {suggestion['type']}{scope}: {suggestion['subject']}")
            if suggestion['body'] is not None:
                for line in suggestion['body'].split('\n'):
                    _emit('   ' + line)
            _emit('   Rationale: ' + suggestion['rationale'])
            _emit('   Model-reported suitability: ' + suggestion['suitability'] + ' (not calibrated)')
    return 0


def _summary(output_format):
    snapshot = read_snapshot()
    data = summarize(snapshot)
    if output_format == 'json':
        _json({'schema_version': intelligence.SCHEMA_VERSION,
               'status': 'complete' if snapshot.files else 'no_changes', 'summary': data})
    else:
        _emit(f"Staged changes: {data['file_count']} file(s), +{data['added']} / -{data['removed']} lines.")
        for item in data['files']:
            _emit(f"{item['status']} {item['file']} [{item['language']}] +{item['added']} / -{item['removed']}")
        if data['secret_indicators']:
            _emit('Warning: potential credential indicators detected. No inference performed.')
    return 0


def _enhanced_review(model, mode, output_format):
    snapshot = read_snapshot()
    report, code = intelligence.review(snapshot, mode, model)
    if output_format == 'json':
        _json(report)
        return code
    _emit(f"Enhanced {mode} review: {report['status']} (limited pattern checks / unverified AI claims).")
    for name, component in report['components'].items():
        _emit(f"  {name}: {component['status']}")
        for row in component.get('coverage', []):
            if row['status'] != 'analyzed':
                _emit(f"    {row['file']}: {row['status']} — {row['reason']}")
    for warning in report['warnings']:
        _emit('Warning: ' + warning)
    for finding in report['findings']:
        location = finding['file']
        if finding['line_start'] is not None:
            location += ':' + str(finding['line_start'])
            if finding['line_end'] != finding['line_start']:
                location += '-' + str(finding['line_end'])
        _emit(f"[{finding['severity'].upper()}] {location}: {finding['issue']} ({finding['category']})")
        for observation in finding['observations']:
            _emit(f"  {observation['source']} / {observation['verification_status']} / {observation['location_status']}:")
            _emit('    Evidence: ' + observation['evidence'])
            _emit('    Suggestion: ' + observation['suggestion'])
    if not report['findings']:
        if report['status'] == 'complete':
            _emit('No findings from available requested checks. This does not guarantee bug-free code.')
        elif report['status'] == 'no_changes':
            _emit('No staged changes. No review performed.')
        elif report['status'] == 'not_applicable':
            _emit('No eligible staged source; no static analysis performed.')
        else:
            _emit('Analysis incomplete; no result can establish a clean review.')
    return code


if __name__ == "__main__":
    sys.exit(main())
