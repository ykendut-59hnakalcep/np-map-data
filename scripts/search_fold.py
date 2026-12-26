"""Name folding for the offline search (vault "70 - Design/71 - Search" §4.4): the contract with the app's
data/search/NameFolding.kt. Change both together, with tests/fold_vectors.tsv (byte-identical in both repos) and
FOLD_VECTORS_SHA256.

fold(text): 1 NFKD, 2 drop every mark (M*), 3 lowercase (no locale), 4 letters without a decomposition (LETTERS),
5 keep letters (L*) and decimal digits (Nd), everything else is a space, 6 collapse spaces and trim.
Standard library only.
"""
import unicodedata

# Step 4, applied after lowercasing. Final sigma: both platforms lowercase a final Σ to ς, the user types σ.
LETTERS = {"ł": "l", "đ": "d", "ð": "d", "ø": "o", "ß": "ss", "æ": "ae", "œ": "oe", "ı": "i", "þ": "th", "ħ": "h",
           "ŧ": "t", "ς": "σ"}
# SHA-256 of tests/fold_vectors.tsv; the app's test asserts the same constant
FOLD_VECTORS_SHA256 = "d6843d633fc6a8f7442f17b9f7addee85b38fc156a16eda48fa68bbea746a013"


def fold(text):
    s = "".join(c for c in unicodedata.normalize("NFKD", text) if unicodedata.category(c)[0] != "M").lower()
    s = "".join(LETTERS.get(c, c) for c in s)
    # category check, not str.isalnum(): that keeps ½, Ⅻ and other No/Nl characters
    s = "".join(c if unicodedata.category(c)[0] == "L" or unicodedata.category(c) == "Nd" else " " for c in s)
    return " ".join(s.split())
