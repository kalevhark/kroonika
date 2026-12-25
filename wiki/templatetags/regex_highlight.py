import re

from django import template
from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe


register = template.Library()

ARG_SEP = "::"
DEFAULTS = (160, 30, "…")   # max_len, pad, ellipsis
# Fragments like [foo bar] are never searched and never highlighted.
BRACKETS_RE = re.compile(r"\[[^\[\]]*\]")
FLAGS = re.IGNORECASE | re.UNICODE


def _compile_patterns(patterns):
    """Accept "pat1 pat2" or an iterable of patterns -> list of compiled regexes."""
    if patterns is None:
        return []
    if isinstance(patterns, str):
        raw = patterns.split()
    else:
        raw = [str(p) for p in patterns]

    compiled = []
    for pat in raw:
        pat = pat.strip()
        if not pat:
            continue
        try:
            compiled.append(re.compile(pat, FLAGS))
        except re.error:
            # Invalid regex from user input -> treat it as a literal.
            compiled.append(re.compile(re.escape(pat), FLAGS))
    return compiled


def _protected_spans(text):
    return [m.span() for m in BRACKETS_RE.finditer(text)]


def _overlaps(span, spans):
    s, e = span
    return any(s < pe and ps < e for ps, pe in spans)


def _merge(spans):
    merged = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [tuple(x) for x in merged]


def find_spans(text, patterns):
    """All non-overlapping match spans, skipping anything inside [...]."""
    protected = _protected_spans(text)
    spans = []
    for rx in _compile_patterns(patterns):
        for m in rx.finditer(text):
            if m.start() == m.end():          # ignore empty matches
                continue
            if _overlaps(m.span(), protected):  # ignore [...] fragments
                continue
            spans.append([m.start(), m.end()])
    return _merge(spans)


def _render(text, spans, start=0, end=None, autoescape=True):
    end = len(text) if end is None else end
    esc = conditional_escape if autoescape else (lambda x: x)
    out, pos = [], start
    for s, e in spans:
        if e <= start or s >= end:
            continue
        s, e = max(s, start), min(e, end)
        out.append(esc(text[pos:s]))
        out.append("<mark>%s</mark>" % esc(text[s:e]))
        pos = e
    out.append(esc(text[pos:end]))
    return "".join(out)


def _window(text, spans, max_len, pad):
    """Pick the window containing the most matches."""
    if not spans:
        return 0, min(len(text), max_len)

    best, best_score = spans[0], -1
    for i, (s, _e) in enumerate(spans):
        limit = s + max_len
        score = sum(1 for a, b in spans[i:] if b <= limit)
        if score > best_score:
            best_score, best = score, spans[i]

    start = max(0, best[0] - pad)
    end = min(len(text), start + max_len)
    if end - start < max_len:
        start = max(0, end - max_len)

    if start > 0:                                   # snap to word boundaries
        nxt = text.find(" ", start)
        if nxt != -1 and nxt < best[0]:
            start = nxt + 1
    if end < len(text):
        prev = text.rfind(" ", start, end)
        if prev != -1 and prev > (spans[-1][0] if spans[-1][1] <= end else start):
            end = prev
    return start, end


def _avoid_brackets(text, start, end):
    """Never cut into the middle of a [...] fragment."""
    for ps, pe in _protected_spans(text):
        if ps < start < pe:
            start = pe
        if ps < end < pe:
            end = ps
    return start, max(start, end)


# @register.simple_tag(takes_context=True)
# def mark_matches(context, text, patterns):
#     """{% mark_matches article.body query %} -> whole text, matches wrapped in <mark>."""
#     text = "" if text is None else str(text)
#     autoescape = context.autoescape if hasattr(context, "autoescape") else True
#     spans = find_spans(text, patterns)
#     return mark_safe(_render(text, spans, autoescape=autoescape))


# @register.simple_tag(takes_context=True)
# def mark_headline(context, text, patterns, max_len=160, pad=30, ellipsis="…"):
#     """{% mark_headline article.body query 200 %} -> snippet around the densest matches."""
#     text = "" if text is None else str(text)
#     autoescape = context.autoescape if hasattr(context, "autoescape") else True
#     max_len, pad = int(max_len), int(pad)

#     spans = find_spans(text, patterns)
#     start, end = _window(text, spans, max_len, pad)
#     start, end = _avoid_brackets(text, start, end)

#     body = _render(text, spans, start, end, autoescape=autoescape)
#     prefix = ellipsis if start > 0 else ""
#     suffix = ellipsis if end < len(text) else ""
#     return mark_safe("%s%s%s" % (prefix, body, suffix))

def _parse_arg(arg, defaults=DEFAULTS):
    """'linn\\w* Tallinn::200::40::...' -> (patterns, max_len, pad, ellipsis)"""
    max_len, pad, ellipsis = defaults
    if arg is None:
        return "", max_len, pad, ellipsis

    parts = str(arg).split(ARG_SEP)
    patterns = parts[0]
    vals = [p.strip() for p in parts[1:]]

    try:
        if len(vals) > 0 and vals[0]:
            max_len = int(vals[0])
        if len(vals) > 1 and vals[1]:
            pad = int(vals[1])
    except (TypeError, ValueError):
        pass                      # bad numbers -> silently keep defaults
    if len(vals) > 2:
        ellipsis = vals[2]
    return patterns, max_len, pad, ellipsis


@register.filter(name="mark_matches", is_safe=True, needs_autoescape=True)
def mark_matches_filter(value, arg="", autoescape=True):
    """{{ article.body|mark_matches:query }}"""
    text = "" if value is None else str(value)
    patterns = _parse_arg(arg)[0]
    spans = find_spans(text, patterns)
    print(text, patterns)
    return mark_safe(_render(text, spans, autoescape=autoescape))


@register.filter(name="mark_headline", is_safe=True, needs_autoescape=True)
def mark_headline_filter(value, arg="", autoescape=True):
    """{{ article.body|mark_headline:"linn\\w*::200::40::..." }}"""
    text = "" if value is None else str(value)
    patterns, max_len, pad, ellipsis = _parse_arg(arg)

    spans = find_spans(text, patterns)
    start, end = _window(text, spans, max_len, pad)
    start, end = _avoid_brackets(text, start, end)

    body = _render(text, spans, start, end, autoescape=autoescape)
    prefix = ellipsis if start > 0 else ""
    suffix = ellipsis if end < len(text) else ""
    return mark_safe("%s%s%s" % (prefix, body, suffix))
