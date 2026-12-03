#!/usr/bin/env python3
"""Robot "Promos Warhammer 40K".

Lit la catégorie Warhammer 40K de Clic29 Hobby (toute la gamme en promo),
repère les dernières boîtes ajoutées et génère un flux RSS (site/feed.xml)
avec image, prix, lien et un lien pour comparer chez Rebel Forge. Le flux est
lu par DraftBot sur le serveur Discord.

Respect du site : le robots.txt de Clic29 interdit les pages triées (?order=),
on lit donc seulement la pagination normale (?page=N), deux fois par jour, avec
une pause entre les pages. Les numéros de produit augmentent à chaque ajout :
les plus grands numéros sont les nouveautés.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"
SITE_DIR = ROOT / "site"
IMG_DIR = SITE_DIR / "img"

SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
MAX_FEED_ITEMS = 30   # produits dans le flux
MAX_PAGES = 60        # sécurité
PAUSE_SECONDS = 1.5   # pause entre deux pages, pour ne pas charger le site

USER_AGENT = "Mozilla/5.0 (compatible; PromosWarhammerBot/1.0)"

SHOP = {
    "key": "clic29",
    "name": "Clic29 Hobby",
    "url": "https://clic29-hobby.fr/4-warhammer-40k",
}

# Rebel Forge bloque les robots (protection Cloudflare) : on ne lit pas leur
# site, chaque promo donne juste un lien vers leurs nouveautés 40K pour comparer.
COMPARE_NAME = "Rebel Forge"
COMPARE_URL = "https://rebelforge.fr/fr/7-warhammer-40k?order=product.date_add.desc"

# Produits qui ne sont pas des boîtes de figurines (mots cherchés dans le titre).
BLACKLIST = [
    "produit fictif", "bon cadeau", "bon d'achat", "carte cadeau",
    "glue", "colle ", "socle", "pinceau", "citadel", "army painter",
    "spray", "vernis", "peinture", "livre", "black library", "roman",
]


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def parse_price(text: str | None) -> float | None:
    if not text:
        return None
    match = re.search(r"(\d[\d\s  .]*,\d{2}|\d+(?:\.\d+)?)", text)
    if not match:
        return None
    raw = match.group(1).replace(" ", "").replace(" ", "").replace(" ", "")
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def euros(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " €"


def clean_title(title: str) -> str:
    title = re.sub(r"^\s*Warhammer(?: 40[,.]?000| 40K)?\s*[–-]\s*", "", title)
    return re.sub(r"\s+", " ", title).strip()


def parse_page(html: bytes) -> tuple[list[dict], bool]:
    """Renvoie (produits de la page, il existe une page suivante)."""
    soup = BeautifulSoup(html, "html.parser")
    products = []
    for art in soup.select(".product-miniature"):
        link = art.select_one(".product-title a")
        pid = art.get("data-id-product")
        if not link or not link.get("href") or not pid or not pid.isdigit():
            continue
        img = art.select_one("img")
        title = link.get_text(" ", strip=True)
        if title.endswith("...") and img is not None and img.get("alt"):
            title = img["alt"]  # Clic29 coupe les titres longs, l'image a le titre complet
        title = clean_title(title)

        image = None
        if img is not None:
            for attr in ("data-full-size-image-url", "data-src", "src"):
                candidate = img.get(attr)
                if candidate and candidate.startswith("http") and "default-" not in candidate:
                    image = candidate
                    break

        price_el = art.select_one(".product-price, .price")
        regular_el = art.select_one(".regular-price")
        products.append({
            "id": int(pid),
            "guid": f"{SHOP['key']}-{pid}",
            "title": title,
            "link": link["href"],
            "source_image": image,
            "price": parse_price(price_el.get_text()) if price_el else None,
            "regular": parse_price(regular_el.get_text()) if regular_el else None,
        })
    has_next = soup.select_one(".pagination a.next:not(.disabled), .pagination a[rel=next]") is not None
    return products, has_next


def crawl() -> list[dict]:
    products: dict[int, dict] = {}
    for page in range(1, MAX_PAGES + 1):
        url = SHOP["url"] if page == 1 else f"{SHOP['url']}?page={page}"
        items, has_next = parse_page(fetch(url))
        for item in items:
            products[item["id"]] = item
        if not items or not has_next:
            break
        time.sleep(PAUSE_SECONDS)
    return list(products.values())


def is_wanted(item: dict) -> bool:
    if not item["price"] or not item["regular"] or item["regular"] <= item["price"]:
        return False  # pas en promo
    return not any(word in item["title"].lower() for word in BLACKLIST)


def load_state() -> dict:
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if state.get("version") == 2:
            return state
    return {"version": 2, "first_seen": {}, "items": []}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def mirror_image(item: dict) -> str | None:
    """Copie l'image dans site/img et renvoie son adresse publique."""
    src = item.get("source_image")
    if not src or not SITE_URL:
        return src
    ext = ".png" if src.lower().endswith(".png") else ".jpg"
    name = f"{item['guid']}{ext}"
    try:
        data = fetch(src)
        if len(data) < 500:
            raise ValueError("image vide")
        (IMG_DIR / name).write_bytes(data)
        return f"{SITE_URL}/img/{name}"
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::Image non récupérée pour {item['title']}: {exc}")
        return src


def build_feed(items: list[dict], now: datetime) -> str:
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">',
        "<channel>",
        "<title>Promos Warhammer 40K</title>",
        f"<link>{escape(SITE_URL or SHOP['url'])}</link>",
        "<description>Les dernières boîtes Warhammer 40K en promo chez Clic29 Hobby, avec un lien pour comparer chez Rebel Forge.</description>",
        "<language>fr</language>",
        f"<lastBuildDate>{format_datetime(now)}</lastBuildDate>",
    ]
    for item in items:
        percent = round((1 - item["price"] / item["regular"]) * 100)
        text = f"{euros(item['price'])} au lieu de {euros(item['regular'])} (-{percent} %) chez {SHOP['name']}"
        title = f"{item['title']} – {euros(item['price'])} (-{percent} %)"
        image = item.get("image")
        compare = f'<a href="{escape(COMPARE_URL)}">Comparer chez {COMPARE_NAME}</a>'
        picture = f'<img src="{escape(image)}" style="width: 100%;" />' if image else ""
        description = f"<div>{picture}<div>{escape(text)} · {compare}</div></div>"
        out += [
            "<item>",
            f"<title>{escape(title)}</title>",
            f"<link>{escape(item['link'])}</link>",
            f'<guid isPermaLink="false">{escape(item["guid"])}</guid>',
            f"<pubDate>{format_datetime(datetime.fromisoformat(item['first_seen']))}</pubDate>",
            "<category>Warhammer 40K</category>",
            f"<description><![CDATA[{description}]]></description>",
        ]
        if image:
            out += [
                f'<enclosure url="{escape(image)}" length="0" type="image/jpeg" />',
                f'<media:content url="{escape(image)}" medium="image" />',
            ]
        out.append("</item>")
    out += ["</channel>", "</rss>", ""]
    return "\n".join(out)


def build_index(items: list[dict]) -> str:
    cards = "\n".join(
        f'<a class="card" href="{escape(i["link"])}"><img src="{escape(i.get("image") or "")}" alt="">'
        f'<b>{escape(i["title"])}</b><span><s>{euros(i["regular"])}</s> {euros(i["price"])}</span></a>'
        for i in items
    )
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Promos Warhammer 40K</title>
<style>body{{font-family:system-ui,sans-serif;background:#16161d;color:#eee;margin:2rem}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:1rem}}
.card{{background:#23232d;border-radius:8px;padding:.8rem;color:inherit;text-decoration:none;display:flex;flex-direction:column;gap:.4rem}}
.card img{{width:100%;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:4px}}
span{{color:#f0a35e}}s{{color:#999}}</style>
<h1>Promos Warhammer 40K</h1><p>Flux RSS : <a href="feed.xml" style="color:#f0a35e">feed.xml</a></p>
<div class="grid">{cards}</div></html>
"""


def main() -> int:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    state = load_state()
    first_seen = state["first_seen"]

    try:
        products = crawl()
        print(f"{SHOP['name']} : {len(products)} produits 40K lus")
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::{SHOP['name']} inaccessible : {exc}")
        products = []

    wanted = sorted((p for p in products if is_wanted(p)), key=lambda p: p["id"], reverse=True)
    if wanted:
        feed_items = wanted[:MAX_FEED_ITEMS]
        for rank, item in enumerate(feed_items):
            if item["guid"] not in first_seen:
                first_seen[item["guid"]] = (now - timedelta(seconds=rank)).isoformat()
                print(f"  nouveau : {item['title']}")
            item["first_seen"] = first_seen[item["guid"]]
        keep = {i["guid"] for i in wanted[:200]}
        state["first_seen"] = {g: t for g, t in first_seen.items() if g in keep}
        state["items"] = feed_items
    else:
        print("::warning::Aucune promo lue, on garde le flux précédent")
        feed_items = state["items"]

    state["last_run"] = now.date().isoformat()  # garde le dépôt actif (GitHub coupe les robots inactifs 60 jours)
    save_state(state)

    IMG_DIR.mkdir(parents=True, exist_ok=True)
    for item in feed_items:
        item["image"] = mirror_image(item)
    (SITE_DIR / "feed.xml").write_text(build_feed(feed_items, now), encoding="utf-8")
    (SITE_DIR / "index.html").write_text(build_index(feed_items), encoding="utf-8")
    print(f"Flux généré : {len(feed_items)} promos 40K")
    return 0


if __name__ == "__main__":
    sys.exit(main())
