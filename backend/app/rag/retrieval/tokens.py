"""Token estimation and passage-safe truncation with a conservative fallback."""

from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=16)
def _encoding(model: str | None):
    try:
        import tiktoken

        try:
            return (
                tiktoken.encoding_for_model(model)
                if model
                else tiktoken.get_encoding("cl100k_base")
            )
        except KeyError:
            return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def estimate_tokens(text: str, model: str | None = None) -> int:
    """Use a real tokenizer when installed; otherwise use a conservative estimate."""
    if not text:
        return 0
    encoding = _encoding(model)
    if encoding is not None:
        return max(1, len(encoding.encode(text, disallowed_special=())))
    return max(1, (len(text) + 3) // 4)


def clamp_text_to_tokens(text: str, max_tokens: int, model: str | None = None) -> str:
    """Keep complete passages when possible, then fall back to a word boundary."""
    if max_tokens <= 0 or not text:
        return ""
    if estimate_tokens(text, model) <= max_tokens:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle], model) <= max_tokens:
            low = middle
        else:
            high = middle - 1
    cut = text[:low].rstrip()
    if not cut:
        return ""
    sentence_end = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"), cut.rfind("\n"))
    if sentence_end >= max(1, len(cut) // 2):
        cut = cut[: sentence_end + 1].rstrip()
    else:
        word_end = cut.rfind(" ")
        if word_end >= max(1, len(cut) // 2):
            cut = cut[:word_end].rstrip()
    return cut
