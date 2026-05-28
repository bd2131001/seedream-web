"""
Grok/xAI 이미지·영상 생성 웹 스튜디오
"""
import os, uuid, json, base64, mimetypes, traceback
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import httpx
from dotenv import load_dotenv

load_dotenv()

# ──────────────────────────────────────────────
# 설정
# ──────────────────────────────────────────────
XAI_API_BASE = "https://api.x.ai/v1"
MOCK_MODE = os.getenv("MOCK_MODE", "false").lower() == "true"

MEDIA = Path("media-library")
DIRS = {
    "images":  MEDIA / "images",
    "edits":   MEDIA / "edits",
    "videos":  MEDIA / "videos",
    "uploads": MEDIA / "uploads",
}
for d in DIRS.values():
    d.mkdir(parents=True, exist_ok=True)

META_FILE = MEDIA / "metadata.json"
if not META_FILE.exists():
    META_FILE.write_text("[]", encoding="utf-8")

app = FastAPI(title="Grok Studio")
app.mount("/media-library", StaticFiles(directory="media-library"), name="media")
templates = Jinja2Templates(directory="templates")


# ──────────────────────────────────────────────
# 유틸
# ──────────────────────────────────────────────
def _get_token() -> str | None:
    return os.getenv("XAI_API_KEY") or os.getenv("XAI_OAUTH_TOKEN")


def _headers() -> dict:
    tok = _get_token()
    if not tok:
        raise ValueError("XAI_API_KEY 또는 XAI_OAUTH_TOKEN 환경변수가 설정되지 않았습니다.")
    return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _save_meta(entry: dict):
    records = json.loads(META_FILE.read_text(encoding="utf-8"))
    records.insert(0, entry)
    META_FILE.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_bytes(data: bytes, folder: str, ext: str) -> Path:
    fname = f"{_stamp()}_{_uid()}.{ext}"
    dest = DIRS[folder] / fname
    dest.write_bytes(data)
    return dest


def _save_b64(b64str: str, folder: str, ext: str) -> Path:
    return _save_bytes(base64.b64decode(b64str), folder, ext)


def _err(msg: str, detail: str = "") -> JSONResponse:
    return JSONResponse(status_code=500, content={"ok": False, "error": msg, "detail": detail})


# ──────────────────────────────────────────────
# Mock 데이터
# ──────────────────────────────────────────────
MOCK_IMG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAYAAACNMs+9AAAAFUlEQVR42mNk"
    "+M9Qz0AEYBxVSF+FABJADveQo0BnAAAAAElFTkSuQmCC"
)

def _mock_image_path(folder: str) -> Path:
    return _save_b64(MOCK_IMG_B64, folder, "png")


# ──────────────────────────────────────────────
# 라우트: 화면
# ──────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/health")
async def health():
    tok = _get_token()
    return {
        "status": "ok",
        "mock_mode": MOCK_MODE,
        "api_key_set": bool(tok),
        "key_type": (
            "XAI_OAUTH_TOKEN" if os.getenv("XAI_OAUTH_TOKEN")
            else "XAI_API_KEY" if os.getenv("XAI_API_KEY")
            else "none"
        ),
    }


# ──────────────────────────────────────────────
# T2I
# ──────────────────────────────────────────────
@app.post("/api/t2i")
async def t2i(
    prompt: str = Form(...),
    n: int = Form(1),
    size: str = Form("1024x1024"),
    model: str = Form("grok-2-image"),
):
    try:
        if MOCK_MODE:
            paths = [_mock_image_path("images") for _ in range(n)]
            results = []
            for p in paths:
                entry = {
                    "type": "t2i", "prompt": prompt, "model": model,
                    "file": str(p), "url": f"/media-library/images/{p.name}",
                    "created_at": _stamp(),
                }
                _save_meta(entry)
                results.append(entry)
            return {"ok": True, "results": results, "mock": True}

        payload = {
            "model": model,
            "prompt": prompt,
            "n": n,
            "response_format": "b64_json",
        }
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.post(f"{XAI_API_BASE}/images/generations",
                             headers=_headers(), json=payload)
        if not r.is_success:
            return _err("API 오류", r.text[:300])

        body = r.json()
        items = body.get("data") or []
        if not items:
            return _err("API 응답이 비어 있습니다.", str(body)[:200])

        results = []
        for item in items:
            b64 = item.get("b64_json") or ""
            if not b64:
                continue
            p = _save_b64(b64, "images", "png")
            entry = {
                "type": "t2i", "prompt": prompt, "model": model,
                "file": str(p), "url": f"/media-library/images/{p.name}",
                "created_at": _stamp(),
            }
            _save_meta(entry)
            results.append(entry)

        return {"ok": True, "results": results}

    except ValueError as e:
        return _err(str(e))
    except Exception:
        return _err("서버 내부 오류", traceback.format_exc()[-300:])


# ──────────────────────────────────────────────
# I2I (이미지 편집)
# ──────────────────────────────────────────────
@app.post("/api/i2i")
async def i2i(
    prompt: str = Form(...),
    image: UploadFile = File(...),
    model: str = Form("grok-2-image"),
):
    try:
        raw = await image.read()
        up = _save_bytes(raw, "uploads", Path(image.filename or "upload.png").suffix.lstrip(".") or "png")

        if MOCK_MODE:
            p = _mock_image_path("edits")
            entry = {
                "type": "i2i", "prompt": prompt, "model": model,
                "file": str(p), "url": f"/media-library/edits/{p.name}",
                "source": str(up), "created_at": _stamp(),
            }
            _save_meta(entry)
            return {"ok": True, "results": [entry], "mock": True}

        b64_img = base64.b64encode(raw).decode()
        mime = mimetypes.guess_type(image.filename or "")[0] or "image/png"

        payload = {
            "model": model,
            "prompt": prompt,
            "image": f"data:{mime};base64,{b64_img}",
            "response_format": "b64_json",
        }
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.post(f"{XAI_API_BASE}/images/edits",
                             headers=_headers(), json=payload)
        if not r.is_success:
            return _err("API 오류", r.text[:300])

        body = r.json()
        items = body.get("data") or []
        if not items:
            return _err("API 응답이 비어 있습니다.", str(body)[:200])

        results = []
        for item in items:
            b64 = item.get("b64_json") or ""
            if not b64:
                continue
            p = _save_b64(b64, "edits", "png")
            entry = {
                "type": "i2i", "prompt": prompt, "model": model,
                "file": str(p), "url": f"/media-library/edits/{p.name}",
                "source": str(up), "created_at": _stamp(),
            }
            _save_meta(entry)
            results.append(entry)

        return {"ok": True, "results": results}

    except ValueError as e:
        return _err(str(e))
    except Exception:
        return _err("서버 내부 오류", traceback.format_exc()[-300:])


# ──────────────────────────────────────────────
# I2V (이미지 → 영상)
# ──────────────────────────────────────────────
@app.post("/api/i2v")
async def i2v(
    prompt: str = Form(...),
    image: UploadFile = File(...),
    model: str = Form("grok-2"),
):
    try:
        raw = await image.read()
        up = _save_bytes(raw, "uploads", Path(image.filename or "upload.png").suffix.lstrip(".") or "png")

        if MOCK_MODE:
            # mock: 작은 빈 mp4 헤더 바이트 저장
            fake_mp4 = bytes.fromhex(
                "000000206674797069736f6d0000020069736f6d69736f32617663316d703431"
            )
            p = _save_bytes(fake_mp4, "videos", "mp4")
            entry = {
                "type": "i2v", "prompt": prompt, "model": model,
                "file": str(p), "url": f"/media-library/videos/{p.name}",
                "source": str(up), "created_at": _stamp(),
            }
            _save_meta(entry)
            return {"ok": True, "results": [entry], "mock": True}

        b64_img = base64.b64encode(raw).decode()
        mime = mimetypes.guess_type(image.filename or "")[0] or "image/png"

        # xAI I2V: chat completions 방식으로 영상 생성 요청
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64_img}"},
                        },
                        {"type": "text", "text": f"Generate a short video: {prompt}"},
                    ],
                }
            ],
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(f"{XAI_API_BASE}/chat/completions",
                             headers=_headers(), json=payload)
        if not r.is_success:
            return _err("API 오류", r.text[:300])

        body = r.json()
        # 영상 URL 또는 b64 추출 시도
        video_url = None
        try:
            content = body["choices"][0]["message"]["content"]
            if isinstance(content, list):
                for part in content:
                    if part.get("type") == "video_url":
                        video_url = part["video_url"]["url"]
                        break
            elif isinstance(content, str) and content.startswith("http"):
                video_url = content
        except (KeyError, IndexError, TypeError):
            pass

        if not video_url:
            return _err("영상 생성 응답에서 영상을 찾을 수 없습니다.", str(body)[:300])

        async with httpx.AsyncClient(timeout=120) as c:
            vr = await c.get(video_url)
        p = _save_bytes(vr.content, "videos", "mp4")
        entry = {
            "type": "i2v", "prompt": prompt, "model": model,
            "file": str(p), "url": f"/media-library/videos/{p.name}",
            "source": str(up), "created_at": _stamp(),
        }
        _save_meta(entry)
        return {"ok": True, "results": [entry]}

    except ValueError as e:
        return _err(str(e))
    except Exception:
        return _err("서버 내부 오류", traceback.format_exc()[-300:])


# ──────────────────────────────────────────────
# 그림 → 프롬프트
# ──────────────────────────────────────────────
@app.post("/api/reverse-prompt")
async def reverse_prompt(
    image: UploadFile = File(...),
    model: str = Form("grok-2-vision-1212"),
):
    try:
        raw = await image.read()
        _save_bytes(raw, "uploads", Path(image.filename or "upload.png").suffix.lstrip(".") or "png")

        if MOCK_MODE:
            return {
                "ok": True,
                "prompt": "A beautiful landscape with mountains and a river, golden hour lighting, photorealistic",
                "description": "산과 강이 있는 아름다운 풍경, 황금빛 조명",
                "mock": True,
            }

        b64_img = base64.b64encode(raw).decode()
        mime = mimetypes.guess_type(image.filename or "")[0] or "image/png"

        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64_img}"},
                        },
                        {
                            "type": "text",
                            "text": (
                                "Analyze this image and provide:\n"
                                "1. A short Korean description (1-2 sentences)\n"
                                "2. An English prompt optimized for AI image generation (detailed, style descriptors)\n\n"
                                "Respond in JSON: {\"description\": \"...\", \"prompt\": \"...\"}"
                            ),
                        },
                    ],
                }
            ],
            "response_format": {"type": "json_object"},
        }
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{XAI_API_BASE}/chat/completions",
                             headers=_headers(), json=payload)
        if not r.is_success:
            return _err("API 오류", r.text[:300])

        body = r.json()
        try:
            content = body["choices"][0]["message"]["content"]
            parsed = json.loads(content) if isinstance(content, str) else content
            return {
                "ok": True,
                "prompt": parsed.get("prompt", ""),
                "description": parsed.get("description", ""),
            }
        except (KeyError, IndexError, json.JSONDecodeError, TypeError):
            return _err("응답 파싱 실패", str(body)[:200])

    except ValueError as e:
        return _err(str(e))
    except Exception:
        return _err("서버 내부 오류", traceback.format_exc()[-300:])


# ──────────────────────────────────────────────
# 라이브러리
# ──────────────────────────────────────────────
@app.get("/api/library")
async def library(limit: int = 50):
    records = json.loads(META_FILE.read_text(encoding="utf-8"))
    # 파일이 실제로 존재하는 것만
    valid = [r for r in records if Path(r.get("file", "")).exists()]
    return {"ok": True, "results": valid[:limit]}
