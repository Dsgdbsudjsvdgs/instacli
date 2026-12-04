#!/usr/bin/env python3
"""
ig_media.py — extract media content from Instagram DM (reel/post) WITHOUT LLM.

Why: Instagram preview frame shows only first caption (burned caption is progressive) -
replying from it is flying blind. Heavy lifting (download video + ffmpeg + vision) is
DETERMINISTIC: runs here, detector gets text and writes response.

Method validated 2026-11-08 (see skill instagram-reel-video-inspect-v2):
  - Video URL format changed: now /o1/v/t2/f2/m367/<hash>, NO .mp4
    and OUTSIDE resource timing → intercept with addScriptToEvaluateOnNewDocument

Fix 2026-11-08 (real bug: bot replied about WRONG video):
  1. FEED POSTS (/p/) load entire feed → intercepted /v/t2/ URLs
     can be from OTHER VIDEOS (ads). Now each downloaded video is
     CHECKED against GraphQL preview_image (ground truth of post).
     If no match → try next candidate; if none match → transcribe
     OWN preview (don't invent content).
  2. Single-file tiles (igm_a.jpg) → concurrent extraction contaminated
     result. Now each msg_id uses own file.
  3. Error not cached forever (1h TTL) — next tick retries.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

# Use INSTACLI_RUNTIME_DIR for isolated runtime state
RUNTIME_DIR = os.environ.get("INSTACLI_RUNTIME_DIR", os.path.expanduser("~/.local/state/instacli"))
SCRATCH = os.path.join(RUNTIME_DIR, "scratch")
CACHE = os.path.join(RUNTIME_DIR, "media_cache.json")

# Vision is OPTIONAL - configure via INSTACLI_VISION_CMD env var
# Default: uses vision-extract.py from skills if available
VISION_CMD = os.environ.get("INSTACLI_VISION_CMD", "")

HOOK = """
(() => {
  window.__media = window.__media || [];
  const push = (u, tag) => { try { if (u && u.indexOf('http') === 0) window.__media.push(tag + ' ' + u); } catch(e){} };
  const of = window.fetch;
  window.fetch = function(...a) { try { push(typeof a[0]==='string'?a[0]:a[0].url, 'FETCH'); } catch(e){} return of.apply(this,a); };
  const oo = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(m,u,...r) { try { push(u,'XHR'); } catch(e){} return oo.call(this,m,u,...r); };
  const os = HTMLMediaElement.prototype.setAttribute;
  HTMLMediaElement.prototype.setAttribute = function(k,v) { try { push(v,'ATTR'); } catch(e){} return os.call(this,k,v); };
})();
"""

VISION_PROMPT = (
    "Grid of frames from a reel (left->right, top->bottom). For EACH frame: "
    "transcribe EXACT text on screen and describe what the person does. Then summarize the joke."
)

VISION_PROMPT_SINGLE = (
    "Transcribe the EXACT text that appears in the image, describe what appears "
    "(people, objects, memes) and summarize the joke/meme in 1-2 sentences. "
    "If there are multiple people or characters, identify each one."
)

# MAD threshold (0-255) between video frame 0 and GraphQL preview.
# Same video (preview = frame 0) -> low MAD; different video -> high MAD.
MAD_MAX = 26.0
MAX_CANDIDATOS = 6
ERRO_TTL_S = 3600


def _cache_get(key):
    try:
        return json.load(open(CACHE)).get(key)
    except Exception:
        return None


def _cache_set(key, val):
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        data = {}
        try:
            data = json.load(open(CACHE))
        except Exception:
            pass
        data[key] = val
        tmp = CACHE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CACHE)
    except Exception:
        pass


def _tag(msg_id):
    return re.sub(r"[^a-zA-Z0-9]", "", str(msg_id))[-12:] or "media"


def _media_meta(c, thread_id, msg_id):
    """Find target_url + preview_image from share (raw GraphQL)."""
    res = c.gql("IGDThreadDetailQuery", patch={
        "min_uq_seq_id": None,
        "thread_fbid": str(thread_id),
        "__relay_internal__pv__IGDInitialMessagePageCountrelayprovider": 12,
    })
    s = json.dumps(res, ensure_ascii=False)
    i = s.find(str(msg_id))
    bloco = s[max(0, i - 200): i + 6000] if i >= 0 else s
    meta = {}
    # Share can be REEL (/reel/, /reels/) or FEED POST (/p/) - IG uses
    # /p/ for regular account videos and /reel/ for vertical format.
    m = re.search(r'"target_url"\s*:\s*"(https://www\.instagram\.com/(?:reel|reels|p|tv)/[^"]+)"', bloco)
    if m:
        meta["target_url"] = m.group(1).split("?")[0].rstrip("/") + "/"
    m = re.search(r'"preview_image"\s*:\s*\{.{0,400}?"url"\s*:\s*"(https://[^"]+)"', bloco, re.S)
    if m:
        meta["preview_url"] = m.group(1).replace("\\u0026", "&").replace("\\/", "/")
        # media id appears in preview filename: <mediaid>_<...>_n.jpg
        mm = re.search(r"/(\d{6,})_", meta["preview_url"])
        if mm:
            meta["media_id"] = mm.group(1)
    return meta


def _mp4_urls(c, reel_url, espera=16):
    """Intercept media URLs from post (new format: /o1/v/t2/...).

    Returns (videos, images, order) - order matters: in feed post IG
    requests post preview THEN its video; entire feed comes first.
    """
    try:
        c.cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": HOOK}, session_id=c.sid)
    except Exception:
        pass
    c.cdp.send("Page.navigate", {"url": reel_url}, session_id=c.sid, timeout=60)
    time.sleep(espera)
    from ig_cdp import evaluate
    raw = evaluate(c.cdp, c.sid, "JSON.stringify(window.__media||[])") or "[]"
    try:
        urls = json.loads(raw)
    except Exception:
        urls = []
    vids, imgs, ordem = [], [], []
    for u in urls:
        url = u.split(" ", 1)[-1]
        if "scontent" not in url:
            continue
        if "/v/t2/" in url or "/v/t1/" in url:
            if url not in vids:
                vids.append(url)
            ordem.append(("v", url))
        elif ".jpg" in url or ".webp" in url:
            if url not in imgs:
                imgs.append(url)
            ordem.append(("i", url))
    return vids, imgs, ordem


# _cookies_header() REMOVED: cookie forwarding is unsafe for public release.
# Downloads now use in-page fetch with credentials:'include' (see _download_inpage)


def _download_inpage(cdp, session_id, url, min_bytes=5000):
    """Download media using in-page fetch (cookies included automatically)."""
    # Remove bytestart/byteend params
    u = re.sub(r"&bytestart=\d+&byteend=\d+", "", url)
    js = """
    (async () => {
      const u = %s;
      const r = await fetch(u, {credentials: 'include'});
      const buf = await r.arrayBuffer();
      const bytes = new Uint8Array(buf);
      // Return as base64 to avoid binary issues in CDP
      let binary = '';
      for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
      return {ok: r.ok, status: r.status, data: btoa(binary), len: bytes.length};
    })()
    """ % json.dumps(u)
    from ig_cdp import evaluate
    res = evaluate(cdp, session_id, js, timeout=120)
    if not res.get("ok"):
        raise RuntimeError(f"download failed: HTTP {res.get('status')}")
    import base64
    data = base64.b64decode(res["data"])
    if len(data) < min_bytes:
        raise RuntimeError(f"download too short ({len(data)}b)")
    return data


def _has_video(path):
    """True if downloaded file has decodable video stream."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=60)
        return "video" in (r.stdout or "")
    except Exception:
        return False


def _frame0(mp4_path, out_jpg):
    # remove old frame: broken download would "inherit" previous candidate's frame
    try:
        os.remove(out_jpg)
    except OSError:
        pass
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mp4_path,
                    "-frames:v", "1", "-q:v", "3", out_jpg],
                   timeout=90, check=False)
    if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 3000:
        return out_jpg
    return None


def _mad(img_a, img_b):
    """Mean absolute difference between two images (0 = same, 255 = opposite)."""
    try:
        from PIL import Image
        import numpy as np
        a = Image.open(img_a).convert("L").resize((32, 32))
        b = Image.open(img_b).convert("L").resize((32, 32))
        d = np.asarray(a, dtype="float32") - np.asarray(b, dtype="float32")
        return float(np.mean(np.abs(d)))
    except Exception:
        return None


def _tiles(mp4_path, tag):
    a = os.path.join(SCRATCH, f"igm_{tag}_a.jpg")
    b = os.path.join(SCRATCH, f"igm_{tag}_b.jpg")
    for p in (a, b):
        try:
            os.remove(p)
        except OSError:
            pass
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mp4_path,
                    "-vf", "fps=1,scale=340:-1,tile=4x3", "-frames:v", "1", a],
                   timeout=120, check=False)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mp4_path,
                    "-vf", "select='gte(t,8)',fps=1,scale=340:-1,tile=4x4",
                    "-frames:v", "1", b], timeout=120, check=False)
    outs = []
    for p in (a, b):
        if os.path.exists(p) and os.path.getsize(p) > 10000:
            outs.append(p)
    return outs


def _vision(paths, prompt=None):
    """Run vision extraction if configured, else return placeholder."""
    if not VISION_CMD:
        return ""
    partes = []
    for p in paths:
        try:
            cmd = [VISION_CMD] + ["--prompt", prompt or VISION_PROMPT, p]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            txt = (r.stdout or "").strip()
            if txt:
                partes.append(txt[:2500])
        except Exception as e:
            partes.append(f"(vision failed on {os.path.basename(p)}: {e})")
    return "\n".join(partes)


def extract(thread_id, msg_id, verbose=False):
    """Return dict with media transcription. Never raises exception."""
    os.makedirs(SCRATCH, mode=0o700, exist_ok=True)
    key = f"{msg_id}"
    tag = _tag(msg_id)
    cached = _cache_get(key)
    if cached:
        # cached error expires (1h) -> next tick retries
        if cached.get("ok"):
            return cached
        try:
            ts = float(cached.get("ts") or 0)
        except Exception:
            ts = 0
        if time.time() - ts < ERRO_TTL_S:
            return cached
    out = {"ok": False, "tipo": "media", "msg_id": msg_id,
           "transcricao": "", "erro": "não processado", "ts": time.time()}
    try:
        from ig_client import IGClient
        c = IGClient(verbose=False)
        c.ensure_tab()
        meta = _media_meta(c, thread_id, msg_id)
        target = meta.get("target_url")
        preview_url = meta.get("preview_url")
        if not target:
            out["erro"] = "URL do reel não encontrada no GraphQL"
            c.close()
            _cache_set(key, out)
            return out
        out["reel_url"] = target
        if preview_url:
            out["preview_url"] = preview_url[:180]

        prev_jpg = os.path.join(SCRATCH, f"igprev_{tag}.jpg")
        prev_ok = False
        if preview_url:
            try:
                # Use in-page fetch for secure download
                data = _download_inpage(c.cdp, c.sid, preview_url, min_bytes=3000)
                with open(prev_jpg, "wb") as f:
                    f.write(data)
                prev_ok = True
            except Exception as e:
                out["preview_erro"] = str(e)[:120]

        vids, _imgs, ordem = _mp4_urls(c, target)
        c.close()

        # real dedupe: same URL appears with different bytestart/byteend
        vistos, uniq = set(), []
        for v in vids:
            base = re.sub(r"&bytestart=\d+&byteend=\d+", "", v)
            if base in vistos:
                continue
            vistos.add(base)
            uniq.append(v)
        vids = uniq

        # PRIORITY: POST's video is requested AFTER its media_id image
        # (in /p/ feed entire feed comes first). Sort by this position -
        # separates correct video from feed ads.
        mid = meta.get("media_id")
        if mid and ordem:
            pos_img = [i for i, (k, u) in enumerate(ordem)
                       if k == "i" and mid in u]
            if pos_img:
                p = pos_img[0]
                depois = [u for k, u in ordem[p:] if k == "v"]
                antes = [u for k, u in ordem[:p] if k == "v"]
                vids = depois + antes

        chosen = None
        melhor = None
        tried = []
        for v in vids[:MAX_CANDIDATOS]:
            mp4 = os.path.join(SCRATCH, f"igm_{tag}.mp4")
            try:
                data = _download_inpage(c.cdp, c.sid, v, min_bytes=20000)
                with open(mp4, "wb") as f:
                    f.write(data)
            except Exception as e:
                tried.append({"url": v[:110], "erro": str(e)[:80]})
                continue
            if not _has_video(mp4):
                tried.append({"url": v[:110], "erro": "sem stream de vídeo"})
                continue
            f0 = os.path.join(SCRATCH, f"igf0_{tag}.jpg")
            got = _frame0(mp4, f0)
            score = _mad(got, prev_jpg) if (got and prev_ok) else None
            if score is not None and score <= MAD_MAX:
                chosen = (mp4, score)
                break
            if score is not None and (melhor is None or score < melhor[1]):
                melhor = (mp4, score)
            tried.append({"url": v[:110], "mad": score})
        out["candidatos"] = tried[:MAX_CANDIDATOS]

        if chosen:
            mp4, score = chosen
            out["fonte"] = "video"
            out["mad"] = round(score, 2)
            out["bytes"] = os.path.getsize(mp4)
            tiles = _tiles(mp4, tag)
            if not tiles:
                out["erro"] = "ffmpeg não gerou tiles válidos"
                _cache_set(key, out)
                return out
            out["tiles"] = len(tiles)
            out["transcricao"] = _vision(tiles)
            out["ok"] = bool(out["transcricao"])
            out["erro"] = None if out["ok"] else "vision sem resultado"
            _cache_set(key, out)
            return out

        # no video matches preview -> use preview (ground truth)
        if prev_ok:
            out["fonte"] = "preview"
            if melhor:
                out["mad_melhor"] = round(melhor[1], 2)
            out["transcricao"] = _vision([prev_jpg], prompt=VISION_PROMPT_SINGLE)
            out["ok"] = bool(out["transcricao"])
            out["erro"] = None if out["ok"] else "vision sem resultado (preview)"
            _cache_set(key, out)
            return out

        out["erro"] = "nenhum vídeo casou com o preview e preview indisponível"
        _cache_set(key, out)
        return out
    except Exception as e:
        out["erro"] = f"{type(e).__name__}: {e}"
        out["ts"] = time.time()
    _cache_set(key, out)
    if verbose:
        print(json.dumps(out, ensure_ascii=False)[:900])
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("thread_id")
    ap.add_argument("msg_id")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.force:
        _cache_set(f"{a.msg_id}", {"ok": False, "ts": 0})
    print(json.dumps(extract(a.thread_id, a.msg_id, verbose=True), ensure_ascii=False, indent=1))