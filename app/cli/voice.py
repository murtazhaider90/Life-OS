"""Download the speech model: python -m app.cli.voice"""
from ..services import hearing

if __name__ == "__main__":
    print("Downloading the speech model, about 150 MB...")
    s = hearing.status() if hearing.downloaded() else hearing.fetch(wait=True)
    print("Done." if s["ready"] else s["error"] or "The model is not ready.")
    raise SystemExit(0 if s["ready"] else 1)
