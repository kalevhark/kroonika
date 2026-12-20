# EstNLTK lemmatiser (thread-safe, cached)
# Vabamorf is expensive to initialise and is not thread-safe, so keep one instance per thread.

import re, threading
from functools import lru_cache
from estnltk import Text

_local = threading.local()
_TSQUERY_UNSAFE = re.compile(r"[^\w\-]", re.UNICODE)
STOPWORDS = {
    "ja","või","ning",
    "aga","et","kui","see",
    "olema","ka","veel","siis","kuid",
    "ei","mis","kes","oma",
    # "isik_", "organisatsioon_", "objekt_",
    # "pilt_", "viide_"
}
SKIP_POS = {"Z"}

def _warm():
    if not getattr(_local, "warm", False):
        Text("soojendus").tag_layer("morph_analysis")
        _local.warm = True

def _clean(lemma: str) -> str:
    return _TSQUERY_UNSAFE.sub("", lemma.lower().replace("_", "").replace("=", ""))


def lemma_map(text: str, *, split_compounds: bool = True) -> list[list]:
    """
    [[start, end, [lemma, compound_part, ...]], ...] over the ORIGINAL string.
    Character offsets are what lets us highlight surface forms later.
    """
    if not text or not text.strip():
        return []
    _warm()
    doc = Text(text)
    doc.tag_layer("morph_analysis")

    out = []
    for span in doc.morph_analysis:
        ann = span.annotations[0]
        if ann.partofspeech in SKIP_POS:
            continue
        lemmas = {_clean(ann.lemma or span.text)}
        # keep every ambiguous reading – better recall for highlighting
        lemmas |= {_clean(a.lemma) for a in span.annotations if a.lemma}
        if split_compounds:
            parts = [p for p in (ann.root_tokens or ()) if len(p) > 2]
            if len(parts) > 1:
                lemmas |= {_clean(p) for p in parts}
        lemmas = {l for l in lemmas if l}
        if not lemmas:
            continue
        out.append([span.start, span.end, sorted(lemmas)])
    return out

def lemmatized_text(text: str) -> str:
    return " ".join(l[2][0] for l in lemma_map(text) if l[2][0] not in STOPWORDS)

@lru_cache(maxsize=2048)
def lemmatize_query(q: str) -> tuple[str, ...]:
    return tuple(l[2][0] for l in lemma_map(q, split_compounds=False) if l[2][0] not in STOPWORDS)
