from urllib.parse import SplitResult, urlsplit


def split_url(url: str) -> SplitResult | None:
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return None
    return parts
