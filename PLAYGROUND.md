# Playground scope and parity

Both editions analyze explicit pasted Python or C/C++ text, at most 32 KiB of UTF-8. Neither runs, imports, compiles to an executable, evaluates or writes that code. NUL and lone carriage-return characters are rejected; CRLF is normalized for display/location alignment. No credential-bearing snippet is sent to a model. The Web edition never makes a backend request. The Local edition sends the snippet only in an authorized POST to its own loopback process and uses the frozen pattern analyzer, not the Git index or Ollama. All supplied lines are eligible rather than just staged additions. Neither edition persists source content automatically. A tour preference may be saved in localStorage; session authorization uses sessionStorage.

| Rule family | Local frozen analyzer | Browser subset |
|---|---|---|
| Python literal zero divisor | AST, including parentheses and multiline forms | Obvious single-line decimal integer zero token after `/`, `//`, `%`, optional sign |
| Python bare exception | AST | Lines beginning with `except:` |
| Python mutable defaults | AST literals/comprehensions on function/lambda arguments | Obvious single-line `def` or `async def` with a `[` or `{` default-like token |
| Python eval/exec | AST direct call name | Direct token followed by `(`, excluding obvious member calls and declarations |
| Python after return | AST direct sibling pattern | Unsupported |
| C/C++ literal integer zero divisor | Lexical, including multiline token whitespace | Single-line lexical token with ordinary integer suffixes |
| C/C++ selected buffer operations | Lexical, six names | Single-line call-like token for gets/strcpy/strcat/sprintf/vsprintf/memcpy |

Comments and common strings are masked. Python triple strings and C++ raw strings are masked; C/C++ directives and backslash-continued comment lines are masked where feasible. This is not a full tokenizer, Python parser or C++ compiler. Browser scanning may miss multiline operands, escaped/complex syntax, f-string expressions, unusual numbers, comprehensions and control flow; it can also report declarations, text that resembles code in unsupported syntax, or default-like tokens in an unrelated expression. C/C++ binding, buffer sizes, macro expansion and reachability are not proven by either lexical analyzer. Invalid Python syntax produces `unavailable` in Local when AST parsing fails; Web cannot determine general syntax validity and reports `limited` for nonempty source, even if no supported pattern is found. Empty source produces `empty`. No finding is not a clean-program guarantee.

## Measured comparison

`tools/playground_parity.py` evaluates 15 original synthetic snippets using both actual implementations. A match is equality of the sorted multiset of `(rule, line_start)` values, not full schema, status, or semantic parity. 12/15 fixtures matched that narrow criterion in this delivery. The browser intentionally missed the AST after-return case, parenthesized divisor and multiline divisor. The invalid-syntax fixture had matching empty findings but different coverage statuses. The fixtures are selected examples, not representative real-world accuracy. See `evidence/2.1/playground-parity.json` for the full result in the engineering delivery. `tools/verify_playground_js.py` additionally asserts browser rule behavior, non-execution, input bounds and command-builder compatibility with the frozen argparse parser.

Before/after snippets are predefined teaching examples tied to recognized rule IDs, not generated patches. Actual relevant source lines are shown separately when available. Suggested fixes are illustrative, require context review and are never automatically applied.
