# -*- coding: utf-8 -*-
"""Arabic text normalisation used on both sides of the index.

The same function runs over indexed lines and over the user's query, so the two
always meet in the same shape. Each step removes a difference an Arabic reader
ignores; none of them changes meaning.
"""
import re
import unicodedata

# harakat, tanween, shadda, sukun, superscript alef, Quranic marks
DIACRITICS = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06dc"
                        "\u06df-\u06e8\u06ea-\u06ed]")
TATWEEL = "\u0640"
BIDI_CONTROLS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u00ad]")

ALEF_FORMS = {"\u0623": "\u0627", "\u0625": "\u0627", "\u0622": "\u0627",
              "\u0671": "\u0627", "\u0672": "\u0627", "\u0673": "\u0627",
              "\u0675": "\u0627"}
YA_FORMS = {"\u0649": "\u064a", "\u06cc": "\u064a"}
# hamza and its seats: dropped entirely. The seat (ؤ ئ) is orthographic, not a
# sound of its own, so dropping it makes مسؤول / مسئول / مسوول meet.
HAMZA_CHARS = "\u0621\u0624\u0626"
TA_MARBUTA = {"\u0629": "\u0647"}

ARABIC_INDIC = {chr(0x0660 + i): str(i) for i in range(10)}
EXTENDED_ARABIC_INDIC = {chr(0x06F0 + i): str(i) for i in range(10)}

PUNCT_MAP = {"\u060c": ",", "\u061b": ";", "\u061f": "?", "\u066a": "%",
             "\u066b": ".", "\u066c": ",", "\u06d4": ".", "\u060f": "",
             "\u00ab": '"', "\u00bb": '"', "\u201c": '"', "\u201d": '"',
             "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-",
             "\u00a0": " "}

_RUN_RE = re.compile(r"([\u0621-\u064a])\1+")


def _collapse_arabic_runs(s):
    """مسوول -> مسول, so a writer who drops the hamza meets the text."""
    return _RUN_RE.sub(r"\1", s)


STEP_ORDER = [
    "unicode NFKC",
    "drop bidi controls and soft hyphen",
    "drop tatweel (kashida)",
    "drop harakat and Quranic marks",
    "unify alef: \u0623 \u0625 \u0622 \u0671 -> \u0627",
    "unify ya: \u0649 -> \u064a",
    "drop hamza and its seats: \u0621 \u0624 \u0626",
    "collapse doubled Arabic letters",
    "unify ta marbuta: \u0629 -> \u0647",
    "Arabic-Indic digits -> 0-9",
    "unify punctuation",
    "collapse whitespace",
]

_TOKEN_RE = re.compile(r"[0-9a-z\u0621-\u064a]+")


def normalize(text):
    """Return the search form of `text` (letters, digits and single spaces)."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = BIDI_CONTROLS.sub("", s)
    s = s.replace(TATWEEL, "")
    s = DIACRITICS.sub("", s)
    out = []
    for ch in s:
        if ch in ALEF_FORMS:
            out.append(ALEF_FORMS[ch])
        elif ch in YA_FORMS:
            out.append(YA_FORMS[ch])
        elif ch in HAMZA_CHARS:
            continue
        elif ch in TA_MARBUTA:
            out.append(TA_MARBUTA[ch])
        elif ch in ARABIC_INDIC:
            out.append(ARABIC_INDIC[ch])
        elif ch in EXTENDED_ARABIC_INDIC:
            out.append(EXTENDED_ARABIC_INDIC[ch])
        elif ch in PUNCT_MAP:
            out.append(PUNCT_MAP[ch])
        else:
            out.append(ch)
    s = "".join(out)
    s = _collapse_arabic_runs(s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def tokens(text):
    """Normalised tokens, in order, with duplicates removed."""
    norm = normalize(text)
    seen, out = set(), []
    for tok in _TOKEN_RE.findall(norm):
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def words(text):
    """Normalised tokens in order, duplicates kept (for phrase work)."""
    return _TOKEN_RE.findall(normalize(text))


_RAW_STOPWORDS = """
من في على عن الى مع هذا هذه ذلك تلك التي الذي الذين ما ماذا متى اين كيف كم
هل ثم او و كان كانت يكون تكون قد لقد لا لم لن ان اذا كل بعض غير بين
عند لدى هو هي هم نحن انا انت عليه عليها فيه فيها به بها له لها كما ايضا
لماذا علام عم بماذا باي اي ذكر اذكر وضح متي اينما حينما
the a an of in on at to for and or is are was were be been what when where how many
why which who whom
"""


def _norm_stopwords(raw):
    """Stopwords are matched against normalised tokens, so normalise them too."""
    out = set()
    for w in raw.split():
        out.update(normalize(w).split())
    return out


STOPWORDS = _norm_stopwords(_RAW_STOPWORDS)


def content_terms(text):
    return [t for t in tokens(text) if t not in STOPWORDS]


PREFIXES = ("\u0627\u0644", "\u0644\u0644", "\u0648\u0627\u0644", "\u0628\u0627\u0644",
            "\u0643\u0627\u0644", "\u0641\u0627\u0644", "\u0648", "\u0641", "\u0628",
            "\u0643", "\u0644")
SUFFIXES = ("\u0647\u0627", "\u0647\u0645", "\u0643\u0645", "\u0646\u0627", "\u0627\u062a",
            "\u064a\u0646", "\u0648\u0646", "\u0627\u0646", "\u0647", "\u064a", "\u0627")


def variants(term):
    """Surface forms a reader would consider the same word.

    Arabic glues the article, prepositions and pronouns onto the word, so the
    index and the question rarely share a spelling. These are bounded, dumb
    affix variants; the ranking still has to earn the match.
    """
    term = normalize(term)
    if not term:
        return set()
    out = {term}
    bases = {term}
    for p in PREFIXES:
        if term.startswith(p) and len(term) - len(p) >= 3:
            bases.add(term[len(p):])
    for b in list(bases):
        out.add(b)
        for s in SUFFIXES:
            if b.endswith(s) and len(b) - len(s) >= 3:
                out.add(b[: -len(s)])
        # the document may carry a suffix the question dropped
        for extra in ("\u0627", "\u0647", "\u0627\u062a", "\u064a\u0646"):
            out.add(b + extra)

    if len(out) > 10:
        out = set(sorted(out, key=len)[:10])
    return out


def describe():
    return list(STEP_ORDER)
