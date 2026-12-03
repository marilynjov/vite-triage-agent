"""Model text made safe to post in a GitHub comment.

An HTML comment opened in model text would hide everything after it, including
the disclaimer, and an @mention would notify someone. Both are neutralised; the
inbox's own markers are added after this, so they still work.
"""


def safe(text: str) -> str:
    return text.replace("<!--", "&lt;!--").replace("@", "@​")
