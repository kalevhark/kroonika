import re
import threading
from functools import lru_cache

from django.conf import settings

from estnltk import Text

_local = threading.local()

# ---------------------------------------------------------------- patterns
PATTERNS = {
    'PATTERN_OBJECTS': settings.KROONIKA['PATTERN_OBJECTS'],
    'PATTERN_PILT':    settings.KROONIKA['PATTERN_PILT'],
    'PATTERN_VIIDE':   settings.KROONIKA['PATTERN_VIIDE'],
}
RE_OBJECTS = re.compile(PATTERNS['PATTERN_OBJECTS'], re.UNICODE)
RE_PILT    = re.compile(PATTERNS['PATTERN_PILT'],    re.UNICODE)
RE_VIIDE   = re.compile(PATTERNS['PATTERN_VIIDE'],   re.UNICODE)

MIN_LEMMA_LEN = 2          # lemmas shorter than this are never indexed
MASK_CHAR     = " "        # same width as the original char -> offsets preserved
INDEX_REFS    = False      # True -> [pilt_3] becomes searchable as "pilt3"
OBJECT_SPAN   = "match"    # "match" = highlight whole markup, "label" = visible text only

WORD_RE   = re.compile(r"[\wÀ-ÿ]+", re.UNICODE)
_UNSAFE   = re.compile(r"[^\w\-]", re.UNICODE)

STOPWORDS = {"ja", "või", "ning", "aga", "et", "kui", "see", "olema", "ka", "veel",
             "siis", "kuid", "ei", "mis", "kes", "oma", "ta", "me", "nii", "ise"}
SKIP_POS  = {"Z"}          # punctuation


def _warm():
    """Vabamorf is not thread-safe -> one warm pipeline per thread."""
    if not getattr(_local, "warm", False):
        Text("soojendus").tag_layer("morph_analysis")
        _local.warm = True


def _clean(lemma: str) -> str:
    """Strip Vabamorf compound markers and tsquery-unsafe chars."""
    return _UNSAFE.sub("", (lemma or "").lower().replace("_", "").replace("=", ""))


def _keep(lemma: str) -> bool:
    return len(lemma) >= MIN_LEMMA_LEN and lemma not in STOPWORDS


# ------------------------------------------------------- markup protection
def protected_spans(text: str) -> list[tuple]:
    """
    All regex-matched markup spans, overlaps removed (longest match wins).
    -> [(start, end, kind, label, type, id), ...]
    """
    found = []
    for m in RE_OBJECTS.finditer(text):
        found.append((m.start(), m.end(), "object", m.group(1), m.group(2), m.group(3)))
    for m in RE_PILT.finditer(text):
        found.append((m.start(), m.end(), "pilt", None, "pilt", m.group(1)))
    for m in RE_VIIDE.finditer(text):
        found.append((m.start(), m.end(), "viide", None, "viide", m.group(1)))

    found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    out, last_end = [], -1
    for sp in found:
        if sp[0] >= last_end:
            out.append(sp)
            last_end = sp[1]
    return out


def mask_markup(text: str, spans) -> str:
    """
    Blank out markup with MASK_CHAR, keeping the string length identical so
    EstNLTK's char offsets remain valid against the ORIGINAL text.
    """
    if not spans:
        return text
    buf = list(text)
    for s, e, *_ in spans:
        for i in range(s, e):
            if buf[i] not in "\n\r":
                buf[i] = MASK_CHAR
    return "".join(buf)


def _markup_tokens(kind, label, typ, oid, *, index_refs) -> list[str]:
    """Literal, NON-lemmatised tokens extracted from a markup span."""
    toks = []
    if kind == "object":
        toks.append(f"{typ}{oid}")                                   # organisatsioon12
        toks += [w.group().lower() for w in WORD_RE.finditer(label or "")]  # surface words
    elif index_refs:
        toks.append(f"{typ}{oid}")                                   # pilt3 / viide19
    return [t for t in (_clean(t) for t in toks) if len(t) >= MIN_LEMMA_LEN]


# ------------------------------------------------------------- public API
def lemma_map(text: str, *, split_compounds: bool = True,
              index_refs: bool = INDEX_REFS,
              object_span: str = OBJECT_SPAN) -> list[list]:
    """
    [[start, end, [lemma, ...], is_markup], ...] over the ORIGINAL string.

    Markup described by PATTERN_OBJECTS / PATTERN_PILT / PATTERN_VIIDE is NOT
    sent to Vabamorf: object labels are indexed verbatim (lowercased), image
    and reference tags are skipped unless index_refs=True.
    """
    if not text or not text.strip():
        return []

    spans = protected_spans(text)
    out: list[list] = []

    # 1. markup spans -> literal tokens, no morphological analysis
    for s, e, kind, label, typ, oid in spans:
        toks = _markup_tokens(kind, label, typ, oid, index_refs=index_refs)
        if not toks:
            continue
        if object_span == "label" and kind == "object" and label:
            ls = text.find(label, s, e)
            if ls != -1:
                out.append([ls, ls + len(label), sorted(set(toks)), True])
                continue
        out.append([s, e, sorted(set(toks)), True])

    # 2. everything else -> EstNLTK
    _warm()
    doc = Text(mask_markup(text, spans))
    doc.tag_layer("morph_analysis")

    for span in doc.morph_analysis:
        ann = span.annotations[0]
        if ann.partofspeech in SKIP_POS:
            continue
        lemmas = {_clean(ann.lemma or span.text)}
        lemmas |= {_clean(a.lemma) for a in span.annotations if a.lemma}
        if split_compounds:
            parts = [p for p in (ann.root_tokens or ()) if len(p) > MIN_LEMMA_LEN]
            if len(parts) > 1:
                lemmas |= {_clean(p) for p in parts}
        lemmas = {l for l in lemmas if _keep(l)}
        if not lemmas:
            continue
        out.append([span.start, span.end, sorted(lemmas), False])

    out.sort(key=lambda r: (r[0], r[1]))
    return out


def lemmatize(text: str, **kw) -> list[str]:
    """Flat lemma list, markup-aware, min length enforced."""
    seen, res = set(), []
    for _, _, lemmas, _ in lemma_map(text, **kw):
        for l in lemmas:
            if len(l) >= MIN_LEMMA_LEN and l not in seen:
                seen.add(l)
                res.append(l)
    return res


def lemmatized_text(text: str, **kw) -> str:
    return " ".join(r[2][0] for r in lemma_map(text, **kw))


@lru_cache(maxsize=2048)
def lemmatize_query(q: str) -> tuple[str, ...]:
    """
    Query side: user may paste markup too, so the same rules apply.
    Compounds are not split here - that is the index's job.
    """
    return tuple(
        l 
        for l 
        in lemmatize(q, split_compounds=False, index_refs=True)
        if len(l) >= MIN_LEMMA_LEN
    )


def strip_markup(text: str) -> str:
    """Readable plain text for headlines/previews: labels kept, tags dropped."""
    text = RE_OBJECTS.sub(lambda m: m.group(1), text)
    text = RE_PILT.sub("", text)
    return RE_VIIDE.sub("", text).strip()
