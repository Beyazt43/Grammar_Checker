"""Recognize text that a correction must preserve verbatim."""

import re


_CODE = re.compile(r"```[\s\S]*?(?:```|\Z)|~~~[\s\S]*?(?:~~~|\Z)|(?P<ticks>`+)[^\r\n]*?(?P=ticks)")
_URL = re.compile(r"(?<!\w)(?:https?://|ftp://|www\.)[^\s<>`\"“”]+", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.IGNORECASE)
_FILE = re.compile(
    r"(?<![\w.])(?:[\w-]+\.)+(?:json|jsonl|yaml|yml|toml|ini|cfg|env|txt|md|csv|tsv|pdf|docx?|"
    r"xlsx?|pptx?|html?|css|js|tsx?|py|ps1|sh|bat|exe|dll|zip|png|jpe?g|svg|xml|log|sql|gguf|"
    r"cpp|c|h|java|rs|go)\b|(?<![\w])\.(?:env|gitignore|gitattributes|npmrc)\b", re.IGNORECASE,
)
_PATH = re.compile(r"(?:\b[A-Za-z]:[\\/]|\\\\|(?<!\w)(?:\.{1,2})?[/\\])(?:[\w.-]+[/\\])*[\w.-]+")
_DATE = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2}(?:st|nd|rd|th)?"
    r"(?:,?\s+\d{4})?\b", re.IGNORECASE,
)
_NUMBER = re.compile(
    r"(?<![\w])(?:[$€£]\s*)?[+−-]?(?:\d+(?:[.,:/-]\d+)*|\.\d+)"
    r"(?:\s*(?:%|°[CF]|[kM]?Ω|µm|μm|[kMGT]i?B\b|[kMGT]?Hz\b|"
    r"(?:mm|cm|km|m|mg|kg|g|ms|min|s|h|mL|L|mV|V|mA|A|W)\b))?"
)
_NUMBER_WORD = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    r"ninety|hundred|thousand|million|billion)\b", re.IGNORECASE,
)
_IDENTIFIER = re.compile(
    r"(?<!\w)--[\w-]+|\b\w+_\w+\b|\b[a-z]+[A-Z][A-Za-z0-9]*\b|"
    r"\b[A-Za-z]+-?\d[\w-]*\b|\b[A-Z]{2,}\b"
)
_SYMBOL = re.compile(r"[\u200d\ufe0e\ufe0f\u2190-\u27bf\U0001f000-\U0001faff]")


def protected_spans(text: str) -> tuple[tuple[int, int], ...]:
    spans = [match.span() for pattern in (_CODE, _EMAIL, _FILE, _PATH, _DATE, _NUMBER, _NUMBER_WORD, _IDENTIFIER, _SYMBOL)
             for match in pattern.finditer(text)]
    for match in _URL.finditer(text):
        url = match[0].rstrip(".,!?;:")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if url:
            spans.append((match.start(), match.start() + len(url)))

    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(end, previous_end))
        else:
            merged.append((start, end))
    return tuple(merged)


def touches_protected(start: int, end: int, spans: tuple[tuple[int, int], ...]) -> bool:
    if start == end:
        return any(left < start < right for left, right in spans)
    return any(start < right and left < end for left, right in spans)


def protected_literals(text: str) -> tuple[str, ...]:
    return tuple(text[start:end] for start, end in protected_spans(text))
