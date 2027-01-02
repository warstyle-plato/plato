"""Private, signed daily news. One Telegram message per approved news item."""
import base64
import datetime as dt
import hashlib
import hmac
import html
import os
import re

import developaid_editorial_outbox as out


def require(ok):
    if not ok:
        raise out.Rejected("invalid_daily_submission")


def submit(core, raw, confirm, signature):
    env = os.environ
    require(env.get("DEVELOPAID_DAILY_PREVIEW") == "1")
    channel = env.get("DEVELOPAID_EDITORIAL_CHANNEL_ID", "")
    require(re.fullmatch(r"-100[0-9]{4,15}", channel))
    hosts = frozenset(h.strip().lower() for h in
                      env.get("DEVELOPAID_EDITORIAL_ALLOWED_SOURCE_HOSTS", "").split(","))
    require(1 <= len(hosts) <= 64 and all(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", h) for h in hosts))
    obj = out._json(raw)
    require(set(obj) == {"news_id", "date", "text", "png"})
    news, date, text, image = (obj[k] for k in ("news_id", "date", "text", "png"))
    require(all(type(v) is str for v in (news, date, text, image)))
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{5,95}", news))
    current = date == dt.datetime.now(out._TZ).date().isoformat()
    require(text == text.strip() and out._parts(text, hosts) == (text,))
    require(not re.search(r"(?i)\b(plato|платон|движок|продакшен|webhook|token)\b|@", text))
    photo = base64.b64decode(image, validate=True)
    if photo:
        require(out._units(text) <= 1024)
        out._check_png(photo)
    content = out.content_hash(text)
    digest = hashlib.sha256(raw).hexdigest()
    issue = "daily:" + news
    require(core._telegram_token() and core._telegram_webhook_enabled())
    ledger = out.Ledger(out._configured_ledger_path(env))
    try:
        cid = out._channel_id(core, int(channel))
        if confirm is not None:
            secret = env.get("DEVELOPAID_DAILY_REVIEW_SECRET", "")
            require(env.get("DEVELOPAID_DAILY_SEND") == "1" and len(secret) >= 32
                    and secret != env.get("DEVELOPAID_ADMIN_KEY") and confirm == digest)
            proof = hmac.digest(secret.encode(), f"daily-v1:{channel}:{digest}".encode(), "sha256").hex()
            require(re.fullmatch("[0-9a-f]{64}", signature) and hmac.compare_digest(proof, signature))
        result = dict(sha256=digest, news_id=news, channel_id=cid,
                      photo_sha256=hashlib.sha256(photo).hexdigest() if photo else None)
        db = ledger.db
        db.execute("BEGIN IMMEDIATE")
        target = db.execute("SELECT channel_id FROM editorial_target WHERE singleton=1").fetchone()
        require(target in (None, (cid,)))
        rows = db.execute("SELECT issue,digest,channel_id FROM editorial_editions "
                          "WHERE issue=? OR commit_sha=?", (issue, content)).fetchall()
        if rows:
            require(rows == [(issue, digest, cid)])
            state, mid = db.execute("SELECT state,message_id FROM editorial_parts "
                                    "WHERE issue=? AND part=0", (issue,)).fetchone()
            if state != "sent":
                return dict(result, status="reconcile")
            require(type(mid) is int and mid > 0)
        elif not current:
            raise out.Rejected("expired_daily_submission")
        elif confirm is None:
            out.check_content(db, content, "daily", reserve=False)
            return dict(result, status="preview", text=text)
        else:
            out.check_content(db, content, "daily", reserve=True)
            db.execute("INSERT OR IGNORE INTO editorial_target VALUES(1,?)", (cid,))
            db.execute("INSERT INTO editorial_editions VALUES(?,?,?,1,?)", (issue, digest, cid, content))
            db.execute("INSERT INTO editorial_parts VALUES(?,0,'attempted',NULL)", (issue,))
            db.execute("COMMIT")
            try:
                if photo:
                    response = core._telegram_send_photo_bytes(cid, photo, "daily.png", html.escape(text))
                else:
                    response = core._telegram_api("sendMessage", {"chat_id": cid, "text": text,
                                                                 "disable_web_page_preview": True})
                ledger.confirm(issue, 0, response, cid)
                mid = response["message_id"]
            except Exception:
                return dict(result, status="reconcile")
        return dict(result, status="sent", message_id=mid, permalink=f"https://t.me/developaid/{mid}")
    finally:
        ledger.close()
