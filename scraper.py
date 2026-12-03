#!/usr/bin/env python3
"""Robot "Promos Warhammer".

Lit les dernières nouveautés Games Workshop en promo chez Clic29 Hobby, puis
génère un flux RSS (site/feed.xml) avec image, prix, lien et un lien pour
comparer chez Rebel Forge. Le flux est lu par DraftBot sur le serveur Discord.

Les images sont recopiées dans site/img/ pour qu'elles s'affichent toujours
dans Discord.
"""
from __future__ import annotations

import json
import os
import re
import sys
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
MAX_STATE_ITEMS = 80   # produits mémorisés
MAX_FEED_ITEMS = 30    # produits dans le flux

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SHOPS = [
    {
        "key": "clic29",
        "name": "Clic29 Hobby",
        "url": "https://clic29-hobby.fr/2-accueil?order=product.date_add.desc",
    },
]

# Rebel Forge bloque les robots (protection Cloudflare) : on ne lit pas leur
# site, chaque promo donne juste un lien vers leurs nouveautés pour comparer.
COMPARE_NAME = "Rebel Forge"
COMPARE_URL = "https://rebelforge.fr/fr/6-games-workshop?order=product.date_add.desc"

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
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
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
    # "Warhammer Age of Sigmar – Fer de Lance : ..." -> "Fer de Lance : ..."
    title = re.sub(r"^\s*Warhammer(?: 40[,.]?000| Age of Sigmar)?\s*[–-]\s*", "", title)
    return re.sub(r"\s+", " ", title).strip()


def parse_shop(shop: dict, html: bytes) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    products = []
    for art in soup.select(".product-miniature"):
        link = art.select_one(".product-title a")
        if not link or not link.get("href"):
            continue
        img = art.select_one("img.product-thumbnail-first") or art.select_one("img")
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
        price = parse_price(price_el.get_text()) if price_el else None
        regular_el = art.select_one(".regular-price")
        regular = parse_price(regular_el.get_text()) if regular_el else None

        if not price or not regular or regular <= price:
            continue  # pas en promo
        if any(word in title.lower() for word in BLACKLIST):
            continue

        pid = art.get("data-id-product") or re.sub(r"\W+", "-", link["href"])[-40:]
        products.append({
            "guid": f"{shop['key']}-{pid}",
            "shop": shop["name"],
            "title": title,
            "link": link["href"],
            "source_image": image,
            "price": price,
            "regular": regular,
            "percent": round((1 - price / regular) * 100),
        })
    return products


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"items": {}}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def mirror_image(item: dict) -> str | None:
    """Copie l'image dans site/img et renvoie son adresse publique."""
    src = item.get("source_image")
    if not src:
        return None
    if not SITE_URL:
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
        "<title>Promos Warhammer</title>",
        f"<link>{escape(SITE_URL or 'https://clic29-hobby.fr')}</link>",
        "<description>Les dernières boîtes Games Workshop en promo chez Clic29 Hobby, avec un lien pour comparer chez Rebel Forge.</description>",
        "<language>fr</language>",
        f"<lastBuildDate>{format_datetime(now)}</lastBuildDate>",
    ]
    for item in items:
        text = f"{euros(item['price'])} au lieu de {euros(item['regular'])} (-{item['percent']} %) chez {item['shop']}"
        title = f"{item['title']} – {euros(item['price'])} (-{item['percent']} %) · {item['shop']}"
        image = item.get("image")
        compare = f'<a href="{escape(COMPARE_URL)}">Comparer chez {COMPARE_NAME}</a>'
        picture = f'<img src="{escape(image)}" style="width: 100%;" />' if image else ""
        description = f"<div>{picture}<div>{escape(text)} · {compare}</div></div>"
        pub = datetime.fromisoformat(item["first_seen"])
        out += [
            "<item>",
            f"<title>{escape(title)}</title>",
            f"<link>{escape(item['link'])}</link>",
            f'<guid isPermaLink="false">{escape(item["guid"])}</guid>',
            f"<pubDate>{format_datetime(pub)}</pubDate>",
            f"<category>{escape(item['shop'])}</category>",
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
        f'<b>{escape(i["title"])}</b><span><s>{euros(i["regular"])}</s> {euros(i["price"])} (-{i["percent"]} %) · {escape(i["shop"])}</span></a>'
        for i in items
    )
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Promos Warhammer</title>
<style>body{{font-family:system-ui,sans-serif;background:#16161d;color:#eee;margin:2rem}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:1rem}}
.card{{background:#23232d;border-radius:8px;padding:.8rem;color:inherit;text-decoration:none;display:flex;flex-direction:column;gap:.4rem}}
.card img{{width:100%;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:4px}}
span{{color:#f0a35e}}s{{color:#999}}</style>
<h1>Promos Warhammer</h1><p>Flux RSS : <a href="feed.xml" style="color:#f0a35e">feed.xml</a></p>
<div class="grid">{cards}</div></html>
"""


def main() -> int:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    state = load_state()
    known = state.setdefault("items", {})
    working_shops = 0

    for shop in SHOPS:
        try:
            products = parse_shop(shop, fetch(shop["url"]))
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::{shop['name']} inaccessible : {exc}")
            continue
        if not products:
            print(f"::warning::{shop['name']} : aucun produit en promo trouvé (la page a peut-être changé)")
            continue
        working_shops += 1
        print(f"{shop['name']} : {len(products)} produits en promo")
        # La page liste les plus récents en premier : on garde cet ordre.
        for rank, product in enumerate(products):
            previous = known.get(product["guid"])
            if previous:
                product["first_seen"] = previous["first_seen"]
            else:
                product["first_seen"] = (now - timedelta(seconds=rank)).isoformat()
                print(f"  nouveau : {product['title']}")
            known[product["guid"]] = product

    newest = sorted(known.values(), key=lambda i: i["first_seen"], reverse=True)
    state["items"] = {i["guid"]: i for i in newest[:MAX_STATE_ITEMS]}
    state["last_run"] = now.date().isoformat()  # garde le dépôt actif (GitHub coupe les robots inactifs 60 jours)
    save_state(state)

    feed_items = newest[:MAX_FEED_ITEMS]
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    for item in feed_items:
        item["image"] = mirror_image(item)
    (SITE_DIR / "feed.xml").write_text(build_feed(feed_items, now), encoding="utf-8")
    (SITE_DIR / "index.html").write_text(build_index(feed_items), encoding="utf-8")
    print(f"Flux généré : {len(feed_items)} produits, {working_shops}/{len(SHOPS)} boutiques lues")
    return 0


if __name__ == "__main__":
    sys.exit(main())
#!/usr/bin/env python3
"""Robot "Promos Warhammer".

Lit les dernières nouveautés Games Workshop en promo chez Rebel Forge et
Clic29 Hobby, puis génère un flux RSS (site/feed.xml) avec image, prix et
lien, lu par DraftBot sur le serveur Discord.

Les images sont recopiées dans site/img/ : certaines boutiques bloquent
l'affichage de leurs images dans Discord, celles hébergées ici passent.
"""
from __future__ import annotations

import json
import os
import re
import sys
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
MAX_STATE_ITEMS = 80   # produits mémorisés
MAX_FEED_ITEMS = 30    # produits dans le flux

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

SHOPS = [
    {
        "key": "rebelforge",
        "name": "Rebel Forge",
        "url": "https://rebelforge.fr/fr/6-games-workshop?order=product.date_add.desc",
    },
    {
        "key": "clic29",
        "name": "Clic29 Hobby",
        "url": "https://clic29-hobby.fr/2-accueil?order=product.date_add.desc",
    },
]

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
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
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
    # "Warhammer Age of Sigmar – Fer de Lance : ..." -> "Fer de Lance : ..."
    title = re.sub(r"^\s*Warhammer(?: 40[,.]?000| Age of Sigmar)?\s*[–-]\s*", "", title)
    return re.sub(r"\s+", " ", title).strip()


def parse_shop(shop: dict, html: bytes) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    products = []
    for art in soup.select(".product-miniature"):
        link = art.select_one(".product-title a")
        if not link or not link.get("href"):
            continue
        img = art.select_one("img.product-thumbnail-first") or art.select_one("img")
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
        price = parse_price(price_el.get_text()) if price_el else None
        regular_el = art.select_one(".regular-price")
        regular = parse_price(regular_el.get_text()) if regular_el else None

        if not price or not regular or regular <= price:
            continue  # pas en promo
        if any(word in title.lower() for word in BLACKLIST):
            continue

        pid = art.get("data-id-product") or re.sub(r"\W+", "-", link["href"])[-40:]
        products.append({
            "guid": f"{shop['key']}-{pid}",
            "shop": shop["name"],
            "title": title,
            "link": link["href"],
            "source_image": image,
            "price": price,
            "regular": regular,
            "percent": round((1 - price / regular) * 100),
        })
    return products


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"items": {}}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def mirror_image(item: dict) -> str | None:
    """Copie l'image dans site/img et renvoie son adresse publique."""
    src = item.get("source_image")
    if not src:
        return None
    if not SITE_URL:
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
        "<title>Promos Warhammer – Rebel Forge &amp; Clic29 Hobby</title>",
        f"<link>{escape(SITE_URL or 'https://rebelforge.fr')}</link>",
        "<description>Les dernières boîtes Games Workshop en promo chez Rebel Forge et Clic29 Hobby.</description>",
        "<language>fr</language>",
        f"<lastBuildDate>{format_datetime(now)}</lastBuildDate>",
    ]
    for item in items:
        text = f"{euros(item['price'])} au lieu de {euros(item['regular'])} (-{item['percent']} %) chez {item['shop']}"
        title = f"{item['title']} – {euros(item['price'])} (-{item['percent']} %) · {item['shop']}"
        image = item.get("image")
        description = f'<div><img src="{escape(image)}" style="width: 100%;" /><div>{escape(text)}</div></div>' if image else escape(text)
        pub = datetime.fromisoformat(item["first_seen"])
        out += [
            "<item>",
            f"<title>{escape(title)}</title>",
            f"<link>{escape(item['link'])}</link>",
            f'<guid isPermaLink="false">{escape(item["guid"])}</guid>',
            f"<pubDate>{format_datetime(pub)}</pubDate>",
            f"<category>{escape(item['shop'])}</category>",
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
        f'<b>{escape(i["title"])}</b><span><s>{euros(i["regular"])}</s> {euros(i["price"])} (-{i["percent"]} %) · {escape(i["shop"])}</span></a>'
        for i in items
    )
    return f"""<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Promos Warhammer</title>
<style>body{{font-family:system-ui,sans-serif;background:#16161d;color:#eee;margin:2rem}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:1rem}}
.card{{background:#23232d;border-radius:8px;padding:.8rem;color:inherit;text-decoration:none;display:flex;flex-direction:column;gap:.4rem}}
.card img{{width:100%;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:4px}}
span{{color:#f0a35e}}s{{color:#999}}</style>
<h1>Promos Warhammer</h1><p>Flux RSS : <a href="feed.xml" style="color:#f0a35e">feed.xml</a></p>
<div class="grid">{cards}</div></html>
"""


def main() -> int:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    state = load_state()
    known = state.setdefault("items", {})
    working_shops = 0

    for shop in SHOPS:
        try:
            products = parse_shop(shop, fetch(shop["url"]))
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::{shop['name']} inaccessible : {exc}")
            continue
        if not products:
            print(f"::warning::{shop['name']} : aucun produit en promo trouvé (la page a peut-être changé)")
            continue
        working_shops += 1
        print(f"{shop['name']} : {len(products)} produits en promo")
        # La page liste les plus récents en premier : on garde cet ordre.
        for rank, product in enumerate(products):
            previous = known.get(product["guid"])
            if previous:
                product["first_seen"] = previous["first_seen"]
            else:
                product["first_seen"] = (now - timedelta(seconds=rank)).isoformat()
                print(f"  nouveau : {product['title']}")
            known[product["guid"]] = product

    newest = sorted(known.values(), key=lambda i: i["first_seen"], reverse=True)
    state["items"] = {i["guid"]: i for i in newest[:MAX_STATE_ITEMS]}
    state["last_run"] = now.date().isoformat()  # garde le dépôt actif (GitHub coupe les robots inactifs 60 jours)
    save_state(state)

    feed_items = newest[:MAX_FEED_ITEMS]
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    for item in feed_items:
        item["image"] = mirror_image(item)
    (SITE_DIR / "feed.xml").write_text(build_feed(feed_items, now), encoding="utf-8")
    (SITE_DIR / "index.html").write_text(build_index(feed_items), encoding="utf-8")
    print(f"Flux généré : {len(feed_items)} produits, {working_shops}/{len(SHOPS)} boutiques lues")
    return 0


if __name__ == "__main__":
    sys.exit(main())
