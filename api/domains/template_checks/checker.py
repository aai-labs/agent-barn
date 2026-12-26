import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace

from api.domains.template_checks.models import TemplateCheckError
from api.domains.template_checks.prompts import FINDER_PROMPT, JUDGE_QUESTIONS
from api.domains.template_checks.rules import CONNECT_LINK, SETTINGS_LINK, PlatformRule, platform_rules

PASSES = 2
ATTEMPTS = 2
MAX_FINDINGS = 60
MAX_SUGGESTION_CHARS = 600
JUDGE_CUTOFF = 0.5
CONTEXT_LINES = 6
WEB_ADDRESS = re.compile(r"(?:https?://|www\.)\S*[\w/]", re.IGNORECASE)

Message = dict[str, str]


class TemplateCheckFailed(Exception):
    def __init__(self, error: TemplateCheckError) -> None:
        super().__init__(error.value)
        self.error = error


@dataclass(frozen=True)
class Verdict:
    breaks: float
    remains: float


@dataclass(frozen=True)
class Conflict:
    file: str
    quote: str
    first_line: int
    last_line: int
    rule_id: str
    suggestion: str | None


Ask = Callable[[list[Message]], str]
Judge = Callable[[Conflict, PlatformRule, Mapping[str, str]], Verdict]


def input_hash(files: Mapping[str, str]) -> str:
    checked = [
        sorted(files.items()),
        [(rule.id, rule.applies, rule.text) for rule in platform_rules()],
        FINDER_PROMPT,
        {name: asdict(question) for name, question in JUDGE_QUESTIONS.items()},
    ]
    return hashlib.sha256(json.dumps(checked, ensure_ascii=False).encode()).hexdigest()


def find_conflicts(
    files: Mapping[str, str],
    rules: Sequence[PlatformRule],
    ask: Ask,
    judge: Judge,
    parallel: int = PASSES,
) -> list[Conflict]:
    by_id = {rule.id: rule for rule in rules}
    conflicts: list[Conflict] = []
    readings = _readings(_finder_messages(files, rules), ask, parallel)
    for found in [found for findings in readings for found in _located(findings, files, by_id)]:
        if any(_same_place(found, known) for known in conflicts):
            continue
        rule = by_id[found.rule_id]
        verdict = _with_retry(lambda found=found, rule=rule: judge(found, rule, files))
        if verdict.breaks < JUDGE_CUTOFF:
            continue
        if verdict.remains >= JUDGE_CUTOFF or _has_unusable_link(found):
            found = replace(found, suggestion=None)
        conflicts.append(found)
    order = list(files)
    return sorted(conflicts, key=lambda conflict: (order.index(conflict.file), conflict.first_line))


def judge_state(conflict: Conflict, rule: PlatformRule, files: Mapping[str, str]) -> dict[str, object]:
    lines = files[conflict.file].split("\n")
    start = max(0, conflict.first_line - 1 - CONTEXT_LINES)
    return {
        "rule": rule.text,
        "rule_applies_to": rule.applies,
        "template_file": conflict.file,
        "passage": conflict.quote,
        "surrounding_text": "\n".join(lines[start : conflict.last_line + CONTEXT_LINES]),
        "suggested_wording": conflict.suggestion or "(none: the passage would stay as it is)",
    }


def _finder_messages(files: Mapping[str, str], rules: Sequence[PlatformRule]) -> list[Message]:
    listed = "\n\n".join(f'<rule id="{rule.id}" applies="{rule.applies}">\n{rule.text}\n</rule>' for rule in rules)
    return [
        {"role": "system", "content": FINDER_PROMPT + listed},
        {"role": "user", "content": json.dumps({"files": dict(files)}, ensure_ascii=False)},
    ]


def _readings(messages: list[Message], ask: Ask, parallel: int) -> list[list[object]]:
    def one_pass(_number: int) -> list[object] | TemplateCheckFailed:
        try:
            return _with_retry(lambda: _findings(ask(messages)))
        except TemplateCheckFailed as failure:
            return failure

    with ThreadPoolExecutor(parallel) as pool:
        answers = list(pool.map(one_pass, range(PASSES)))
    failures = [answer for answer in answers if isinstance(answer, TemplateCheckFailed)]
    if len(failures) == PASSES:
        raise failures[0]
    return [answer for answer in answers if not isinstance(answer, TemplateCheckFailed)]


def _with_retry[T](call: Callable[[], T]) -> T:
    for _ in range(ATTEMPTS - 1):
        try:
            return call()
        except TemplateCheckFailed as failure:
            if failure.error == TemplateCheckError.SPEND_LIMIT_REACHED:
                raise
    return call()


def _findings(answer: str) -> list[object]:
    try:
        payload = json.loads(answer)
    except ValueError:
        raise TemplateCheckFailed(TemplateCheckError.MODEL_ERROR) from None
    findings = payload.get("findings") if isinstance(payload, dict) else None
    if not isinstance(findings, list):
        raise TemplateCheckFailed(TemplateCheckError.MODEL_ERROR)
    return findings[:MAX_FINDINGS]


def _located(
    findings: Sequence[object], files: Mapping[str, str], by_id: Mapping[str, PlatformRule]
) -> Iterator[Conflict]:
    reported: Counter[tuple[str, str, str]] = Counter()
    for item in findings:
        found = _locate(item, files, by_id, reported)
        if found is not None:
            yield found


def _locate(
    item: object,
    files: Mapping[str, str],
    by_id: Mapping[str, PlatformRule],
    reported: Counter[tuple[str, str, str]],
) -> Conflict | None:
    if not isinstance(item, dict):
        return None
    file, quote, rule, suggestion = (item.get(key) for key in ("file", "quote", "rule", "suggestion"))
    if not (isinstance(file, str) and isinstance(quote, str) and isinstance(rule, str)):
        return None
    words = quote.split()
    if rule not in by_id or file not in files or not words:
        return None
    places = list(re.finditer(r"\s+".join(map(re.escape, words)), files[file]))
    same = (file, rule, " ".join(words))
    if reported[same] >= len(places):
        return None
    match = places[reported[same]]
    reported[same] += 1
    first = files[file].count("\n", 0, match.start()) + 1
    usable = isinstance(suggestion, str) and 0 < len(suggestion.strip()) <= MAX_SUGGESTION_CHARS
    return Conflict(
        file=file,
        quote=match.group(0),
        first_line=first,
        last_line=first + match.group(0).count("\n"),
        rule_id=rule,
        suggestion=suggestion.strip() if usable else None,
    )


def _has_unusable_link(conflict: Conflict) -> bool:
    suggestion = conflict.suggestion or ""
    new_addresses = set(WEB_ADDRESS.findall(suggestion)) - set(WEB_ADDRESS.findall(conflict.quote))
    return bool(new_addresses) or SETTINGS_LINK in suggestion or CONNECT_LINK in suggestion


def _same_place(one: Conflict, other: Conflict) -> bool:
    return (one.file, one.rule_id) == (other.file, other.rule_id) and (
        one.first_line <= other.last_line and other.first_line <= one.last_line
    )
