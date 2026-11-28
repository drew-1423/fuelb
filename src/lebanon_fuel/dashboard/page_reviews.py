"""Lightweight editorial quotes for the Fuel Prices overview."""
from base64 import b64encode
from functools import lru_cache
from html import escape
from pathlib import Path

QUOTES = (
    "sadik approved",
    "ana hebbo heda website",
    "miya miya",
    "very good. Still waiting for salary forecast.",
    "I check it every morning before asking dollar aw Lebnene?",
    "please India vs Pakistan cricket matches forecast.",
)


@lru_cache(maxsize=1)
def markup():
    directory = Path(__file__).parent
    items = []
    for index, quote in enumerate(QUOTES, start=1):
        photo = b64encode((directory / f"fuel-review-{index}.webp").read_bytes()).decode("ascii")
        items.append(
            '<li class="fuel-review">'
            f'<img src="data:image/webp;base64,{photo}" alt="" width="56" height="56" '
            'loading="lazy" decoding="async">'
            f'<blockquote>“{escape(quote)}”</blockquote></li>'
        )
    return (
        '<section class="fuel-reviews" aria-labelledby="fuel-reviews-title">'
        '<h2 id="fuel-reviews-title">Reviews</h2>'
        '<p>A little forecourt humor.</p>'
        '<ul class="fuel-reviews-grid" role="list">' + "".join(items) + "</ul></section>"
    )
