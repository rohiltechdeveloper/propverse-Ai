"""Run once from the backend folder:  python patch_user_listings.py
Lets users upload photos up to 10 MB and saves each one as a small JPEG
(longest side 1280 px), so uploads stop failing and the Home list loads fast."""
from pathlib import Path

FILE = Path("app/routers/user_listings.py")
text = FILE.read_text(encoding="utf-8")
if "def shrink(" in text:
    raise SystemExit("Already patched")


def swap(old: str, new: str):
    global text
    if text.count(old) != 1:
        raise SystemExit(f"Could not find this line, nothing changed:\n{old}")
    text = text.replace(old, new)


swap("import json\n", "import io\nimport json\n")
swap("from pydantic import BaseModel, EmailStr, Field\n",
     "from PIL import Image, ImageOps\nfrom pydantic import BaseModel, EmailStr, Field\n")
swap("from sqlalchemy.orm import Mapped, Session, mapped_column\n",
     "from sqlalchemy.orm import Mapped, Session, mapped_column\n"
     "from starlette.concurrency import run_in_threadpool\n")
swap("MAX_PHOTOS, MAX_BYTES = 5, 3 * 1024 * 1024\n",
     "MAX_PHOTOS, MAX_BYTES = 5, 3 * 1024 * 1024  # MAX_BYTES: size of a saved file\n"
     "MAX_UPLOAD = 10 * 1024 * 1024  # what a user may send; it is shrunk before saving\n")

start = text.index("async def read_image(request: Request)")
end = text.index('@router.post("/user-listings/{listing_id}/photos"')
text = text[:start] + '''def shrink(raw: bytes, side: int, quality: int) -> bytes:
    """Rotate upright, resize and save as JPEG. This also removes GPS / metadata."""
    try:
        img = Image.open(io.BytesIO(raw))
        if img.width * img.height > 50_000_000:
            raise ValueError("image is too large")
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):  # transparent PNG -> white background
            img = img.convert("RGBA")
            flat = Image.new("RGB", img.size, "white")
            flat.paste(img, mask=img.getchannel("A"))
            img = flat
        else:
            img = img.convert("RGB")
        img.thumbnail((side, side))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=quality)
    except Exception:
        raise HTTPException(400, "This file is not a valid image")
    if out.tell() > MAX_BYTES:
        raise HTTPException(413, "Image is too large even after shrinking")
    return out.getvalue()


async def read_image(request: Request, side: int = 1280,
                     quality: int = 80) -> tuple[bytes, str]:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_UPLOAD:
            raise HTTPException(413, "Image must be under 10 MB")
    is_jpeg = body[:3] == b"\\xff\\xd8\\xff"
    is_png = body[:8] == b"\\x89PNG\\r\\n\\x1a\\n"
    is_webp = body[:4] == b"RIFF" and body[8:12] == b"WEBP"
    if not (is_jpeg or is_png or is_webp):
        raise HTTPException(415, "Only JPG, PNG or WEBP")
    return await run_in_threadpool(shrink, bytes(body), side, quality), "image/jpeg"


''' + text[end:]
swap("data, ctype = await read_image(request)",
     "data, ctype = await read_image(request, side=1600, quality=85)  # documents: a bit sharper")
FILE.write_text(text, encoding="utf-8")
print("Done. Restart the backend.")