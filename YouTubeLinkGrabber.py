#!/usr/bin/env python3
"""Generate an IPTV M3U playlist from public YouTube livestreams using yt-dlp.
Only genuine HLS manifest URLs are emitted; failed channels are skipped.
"""
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET
from yt_dlp import YoutubeDL

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("youtube_m3u")


class QuietLogger:
    def debug(self, msg): pass
    def warning(self, msg): logging.warning("%s", msg)
    def error(self, msg): logging.error("%s", msg)


def parse_channels(path):
    result, current = [], None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "||" in line:
            parts = [x.strip() for x in line.split("||", 2)]
            current = dict(name=parts[0], id=parts[1], category=parts[2].title()) if len(parts) == 3 and all(parts) else None
        elif current and line.startswith(("https://", "http://")):
            current["source_url"] = line
            result.append(current)
            current = None
        else:
            current = None
    return result


def is_hls(fmt):
    protocol = (fmt.get("protocol") or "").lower()
    format_id = (fmt.get("format_id") or "").lower()
    url = fmt.get("url") or ""
    path = urlparse(url).path.lower()
    return protocol in {"m3u8", "m3u8_native"} or ("hls" in format_id and url.startswith("https://")) or path.endswith(".m3u8") or "/api/manifest/hls_playlist/" in path


def extract_hls(source_url):
    opts = dict(quiet=True, no_warnings=True, logger=QuietLogger(), noplaylist=True,
                skip_download=True, socket_timeout=25, retries=2, fragment_retries=2)
    cookiefile = os.environ.get("YOUTUBE_COOKIES_FILE")
    if cookiefile and Path(cookiefile).is_file():
        opts["cookiefile"] = cookiefile
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(source_url, download=False)
    if not info:
        raise RuntimeError("yt-dlp returned no stream information")
    candidates = [f for f in (info.get("formats") or []) if f.get("url") and is_hls(f)]
    top = {"url": info.get("url"), "protocol": info.get("protocol"), "format_id": info.get("format_id")}
    if top["url"] and is_hls(top):
        candidates.append(top)
    if not candidates:
        raise RuntimeError("No HLS manifest returned; stream may be offline, restricted, or require verification")
    chosen = max(candidates, key=lambda f: (float(f.get("tbr") or 0), int(f.get("height") or 0)))
    parsed = urlparse(chosen["url"])
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError("Extractor returned an invalid HLS URL")
    return dict(url=chosen["url"], title=info.get("title") or "Live stream",
                description=(info.get("description") or "")[:1000],
                thumbnail=info.get("thumbnail") or "")


def attr(s):
    return (s or "").replace('"', "'").replace("\n", " ").strip()


def make_epg(channels):
    tz = ZoneInfo("Europe/London")
    now = datetime.now(tz).replace(minute=0, second=0, microsecond=0)
    tv = ET.Element("tv", {"generator-info-name": "YouTube Live EPG (yt-dlp)"})
    for c in channels:
        ch = ET.SubElement(tv, "channel", {"id": c["id"]})
        ET.SubElement(ch, "display-name", {"lang": "en"}).text = c["name"]
        for i in range(8):
            start = now + timedelta(hours=3*i)
            end = start + timedelta(hours=3)
            p = ET.SubElement(tv, "programme", {"channel": c["id"],
                "start": start.strftime("%Y%m%d%H%M%S %z"),
                "stop": end.strftime("%Y%m%d%H%M%S %z")})
            ET.SubElement(p, "title", {"lang": "en"}).text = c["title"]
            ET.SubElement(p, "desc", {"lang": "en"}).text = c["description"] or "Live stream"
            if c["thumbnail"]:
                ET.SubElement(p, "icon", {"src": c["thumbnail"]})
    return ET.tostring(tv, encoding="utf-8", xml_declaration=True)


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s: %(message)s")
    source = ROOT / "youtubeLink.txt"
    if not source.exists():
        LOG.error("youtubeLink.txt not found")
        return 1
    channels = parse_channels(source)
    lines, successful = ["#EXTM3U"], []
    for channel in channels:
        try:
            LOG.info("Extracting %s", channel["name"])
            item = {**channel, **extract_hls(channel["source_url"])}
            successful.append(item)
            lines += [f'#EXTINF:-1 tvg-id="{attr(item["id"])}" tvg-name="{attr(item["name"])}" group-title="{attr(item["category"])}",{attr(item["name"])}', item["url"]]
            LOG.info("Added %s", item["name"])
        except Exception as exc:
            LOG.error("Skipped %s: %s", channel["name"], exc)
    (ROOT / "youtube.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (ROOT / "epg.xml").write_bytes(make_epg(successful))
    LOG.info("Extracted %d/%d channels", len(successful), len(channels))
    return 2 if channels and not successful else 0


if __name__ == "__main__":
    raise SystemExit(main())
                       
