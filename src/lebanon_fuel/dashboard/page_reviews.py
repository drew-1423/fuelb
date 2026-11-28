"""Lightweight customer review section for the Fuel Prices overview."""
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
            f'<img src="data:image/webp;base64,{photo}" alt="" width="76" height="76" '
            'loading="lazy" decoding="async">'
            '<div class="fuel-review-content">'
            '<div class="fuel-review-meta"><span class="fuel-review-author">Fuel community</span></div>'
            '<div class="fuel-review-stars" role="img" aria-label="Rated 5 out of 5 stars">★★★★★</div>'
            f'<p class="fuel-review-copy">{escape(quote)}</p>'
            '</div></li>'
        )
    return (
        '<section class="fuel-reviews" aria-labelledby="fuel-reviews-title">'
        '<div class="fuel-reviews-heading"><h2 id="fuel-reviews-title">What drivers are saying</h2>'
        '<p>Feedback from the Lebanon fuel community</p></div>'
        '<ul class="fuel-reviews-grid" role="list">' + "".join(items) + "</ul></section>"
    )
