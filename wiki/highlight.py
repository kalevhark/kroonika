import html, re
from typing import Iterable, Sequence

WORD_RE = re.compile(r"\w+", re.UNICODE)
Span = tuple[int, int]


def _hit(token_lemmas: Sequence[str], wanted: set[str], prefix: bool) -> bool:
    for l in token_lemmas:
        if l in wanted:
            return True
        if prefix and any(l.startswith(w) for w in wanted):
            return True
    return False


def match_spans(lmap, q_lemmas, *, mode="or", prefix=True) -> list[Span]:
    """Every token in the lemma map whose lemma(s) the query matches."""
    q = tuple(q_lemmas)
    if not q or not lmap:
        return []
    if mode == "phrase":                       # consecutive lemma run
        spans, n, m = [], len(lmap), len(q)
        for i in range(n - m + 1):
            if all(_hit(lmap[i + k][2], {q[k]}, prefix) for k in range(m)):
                spans.append((lmap[i][0], lmap[i + m - 1][1]))
        return spans
    wanted = set(q)
    return [(s, e) for s, e, lem in lmap if _hit(lem, wanted, prefix)]


def merge_spans(spans: Iterable[Span], gap: int = 0) -> list[Span]:
    out = []
    for s, e in sorted(spans):
        if out and s - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [tuple(x) for x in out]


def mark_all(text, spans, *, start_sel="<mark>", stop_sel="</mark>", escape=True) -> str:
    """Mark EVERY match in the full text (no truncation)."""
    esc = html.escape if escape else (lambda x: x)
    buf, pos = [], 0
    for s, e in merge_spans(spans, gap=1):     # gap=1 glues 'inimese kaart' visually
        buf += [esc(text[pos:s]), start_sel, esc(text[s:e]), stop_sel]
        pos = e
    buf.append(esc(text[pos:]))
    return "".join(buf)


def make_headline(text, spans, *, radius=6, max_fragments=3, sep=" … ",
                  start_sel="<mark>", stop_sel="</mark>", escape=True,
                  fallback_words=25) -> str:
    """
    Drop-in SearchHeadline replacement.
    max_fragments=None  -> mark the whole text (mark_all).
    """
    spans = merge_spans(spans, gap=1)
    if max_fragments is None:
        return mark_all(text, spans, start_sel=start_sel, stop_sel=stop_sel, escape=escape)

    words = [(m.start(), m.end()) for m in WORD_RE.finditer(text)]
    if not spans or not words:
        head = " ".join(text.split()[:fallback_words])
        head = html.escape(head) if escape else head
        return head + ("…" if len(text.split()) > fallback_words else "")

    frags: list[list] = []
    for hs, he in spans:
        i = next((k for k, (s, e) in enumerate(words) if e > hs), 0)
        j = next((k for k in range(len(words) - 1, -1, -1) if words[k][0] < he), i)
        fs = words[max(0, i - radius)][0]
        fe = words[min(len(words) - 1, j + radius)][1]
        if frags and fs <= frags[-1][1]:                  # overlapping windows merge
            frags[-1][1] = max(frags[-1][1], fe)
            frags[-1][2].append((hs, he))
        else:
            frags.append([fs, fe, [(hs, he)]])

    total = len(frags)
    parts = []
    for fs, fe, hits in frags[:max_fragments]:
        parts.append(mark_all(text[fs:fe], [(s - fs, e - fs) for s, e in hits],
                              start_sel=start_sel, stop_sel=stop_sel, escape=escape))
    out = sep.join(parts)
    if frags[0][0] > 0:
        out = "…" + out
    if frags[min(total, max_fragments) - 1][1] < len(text) or total > max_fragments:
        out = out + "…"
    return out
