import json
import os
import re
import time
from typing import Any
from urllib.parse import quote_plus
from bs4 import BeautifulSoup
from curl_cffi import requests

# ==========================================
# CONFIGURARE
# ==========================================
DISCORD_WEBHOOK_URL = os.getenv(
    "DISCORD_WEBHOOK_URL"
)
SEARCH_QUERIES: list[str] = [
    "iphone 6s",
    "iphone 6",
    "iphone se",
    "iphone 5s",
    "iphone 5",
    "iphone 4s",
    "iphone 4",
]
MIN_PRICE: float = 1.0
MAX_PRICE: float = 450.0
DB_FILE: str = "seen_listings.json"

# Only iPhones with a 3.5mm headphone jack:
# iPhone (2G/1st gen), 3G, 3GS, 4, 4s, 5, 5c, 5s, 6, 6 Plus, 6s, 6s Plus, SE (1st gen / 2016)
HEADPHONE_JACK_IPHONE_RE = re.compile(
    r"\biphone\s*(?:2g|3gs?|4s?|5[cs]?|6s?(?:\s*plus|\s*\+)?|se(?:\s*(?:1|1st|2016))?)\b",
    re.IGNORECASE,
)

# Newer iPhones (no 3.5mm headphone jack) — also catches multi-model accessory/bundle titles
NO_JACK_IPHONE_RE = re.compile(
    r"\b(?:"
    r"iphone\s*(?:7|8|x[rs]?|1[1-9])"
    r"|se\s*\(?\s*(?:2|3|2020|2022|2nd|3rd|gen\.?\s*[23]|genera[tț]ia\s*[23]|a\s*[23]-a)\s*\)?"
    r"|(?:2nd|3rd|[23]\.)\s*gen(?:eration|eracji)?"
    r"|se[23]"
    r")\b",
    re.IGNORECASE,
)

BLACKLIST: list[str] = [
    # Cases, covers, screen protectors (RO / EN / PL / HU / CZ / GR / HR)
    "husa", "husă", "huse", "carcasa", "carcasă", "carcase", "folie", "folii",
    "fólia", "üvegfólia", "sticla", "sticlă", "tempered", "case", "cover",
    "etui", "pokrowiec", "obudowa", "plecki", "szklo", "szkło", "sklo",
    "sklíčka", "tok", "pouzdro", "kryt", "maskica", "θήκη", "θηκη",
    "bumper", "pouch", "sleeve", "wallet", "portofel", "magsafe",
    "ringke", "spigen", "otterbox",
    # Chargers, cables, audio, mounts, car kits, accessories
    "cablu", "cabluri", "incarcator", "încărcător", "adaptor", "adapter",
    "casti", "căști", "earpods", "airpods", "earphones", "headphones",
    "sluchawki", "słuchawki", "ladowarka", "ładowarka", "kabel", "charger",
    "nabíjecí", "dock", "stand", "suport", "holder", "trepied", "tripod",
    "powerbank", "selfie", "gimbal", "armband", "banderola", "snur", "șnur",
    "lanyard", "stylus", "creion", "car kit", "hands-free",
    # Framed teardown art / display frames
    "tablou", "teardown", "frame", "obraz", "v rámu", "rozebraný",
    # Spare parts, boxes, broken, iCloud-locked, fakes
    "piese", "piesa", "piesă", "parts", "dezmembrari", "dezmembrări", "dezmembrez",
    "ecran", "ekran", "display", "lcd", "wyświetlacz", "touchscreen", "digitizer",
    "geam", "baterie", "acumulator", "placa de baza", "placă de bază",
    "motherboard", "difuzor", "microfon", "flex", "conector", "konektor",
    "kamera", "buton", "sim tray", "tava sim", "tavita sim", "tăviță sim",
    "capac spate", "rama", "ramă", "housing", "chassis",
    "cutie", "cutii", "box only", "empty box", "pudelko", "pudełko", "doboz",
    "czesci", "części", "ανταλλακτικά", "μη λειτουργικά",
    "uszkodzony", "uszkodzona", "uszkodzone", "do wymiany", "nie działa",
    "defect", "defecta", "defectă", "stricat", "spart", "sparta", "spartă",
    "crapat", "crăpat", "blocat", "zablokow", "icloud", "locked", "fmi on",
    "mdm", "codat", "parola", "parolă", "parolat", "activation lock", "bypass",
    "nu porneste", "nu pornește", "broken", "cracked",
    "dummy", "macheta", "machetă", "replica", "replică", "clona", "clonă",
    "fake", "utángyártott",
    # Other Apple / non-iPhone devices
    "ipad", "ipod", "macbook", "apple watch", "imac",
    "samsung", "xiaomi", "huawei", "redmi", "oppo", "realme", "nokia",
    "motorola", "sony", "pixel", "oneplus",
]


def is_valid_iphone_listing(title: str) -> bool:
    lower_title = title.lower()
    if not HEADPHONE_JACK_IPHONE_RE.search(lower_title):
        return False
    if NO_JACK_IPHONE_RE.search(lower_title):
        return False
    if any(word in lower_title for word in BLACKLIST):
        return False
    return True


def _parse_price(price_text: str) -> float:
    cleaned = re.sub(r"[^\d.,]", "", price_text)
    if not cleaned:
        return 0.0
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def load_seen_listings() -> dict[str, float]:
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_seen_listings(data: dict[str, float]) -> None:
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)


def send_discord_alert(
    title: str,
    price: float,
    link: str,
    platform: str = "OLX.ro",
    is_price_drop: bool = False,
    old_price: float = 0.0,
) -> None:
    if not DISCORD_WEBHOOK_URL:
        return

    embed: dict[str, Any] = {
        "title": f"🚨 PRICE DROP ALERT! ({platform})" if is_price_drop else f"📱 NEW IPHONE FOUND! ({platform})",
        "description": f"**[{title}]({link})**",
        "color": 3066993 if not is_price_drop else 15158332,
        "fields": [
            {
                "name": "Price",
                "value": (
                    f"~~{old_price} RON~~ ➡️ **{price} RON**"
                    if is_price_drop
                    else f"**{price} RON**"
                ),
                "inline": True,
            },
            {"name": "Platform", "value": platform, "inline": True},
        ],
        "footer": {"text": "clau original iphone tracker™️"},
    }

    payload = json.dumps({"username": "Charizard", "embeds": [embed]})
    headers = {"Content-Type": "application/json"}

    try:
        response = requests.post(
            DISCORD_WEBHOOK_URL,
            data=payload,
            headers=headers,
            timeout=10,
        )
        if response.status_code == 429:
            retry_after = 1.0
            try:
                retry_after = float(response.json().get("retry_after", retry_after))
            except Exception:
                header_val = response.headers.get("Retry-After")
                if header_val:
                    try:
                        retry_after = float(header_val)
                    except ValueError:
                        pass
            time.sleep(min(max(retry_after, 0.1), 10.0))
            response = requests.post(
                DISCORD_WEBHOOK_URL,
                data=payload,
                headers=headers,
                timeout=10,
            )

        if response.status_code not in (200, 204):
            print(f"[DISCORD ERROR] Status {response.status_code}: {response.text[:200]}")
        else:
            time.sleep(0.5)
    except Exception as e:
        print(f"[DISCORD ERROR] {e}")


def check_olx(seen_listings: dict[str, float]) -> bool:
    has_changes = False
    session = requests.Session()

    for query in SEARCH_QUERIES:
        slug = re.sub(r"\s+", "-", query.strip().lower())
        url = (
            f"https://www.olx.ro/oferte/q-{slug}/"
            f"?search%5Bfilter_float_price%3Afrom%5D={int(MIN_PRICE)}"
            f"&search%5Bfilter_float_price%3Ato%5D={int(MAX_PRICE)}"
        )

        try:
            response = session.get(url, impersonate="chrome", timeout=15)
            print(f"[OLX:{query}] Status: {response.status_code}")
            if response.status_code != 200:
                continue

            soup = BeautifulSoup(response.text, "html.parser")
            listings = (
                soup.find_all("div", data_testid="l-card")
                or soup.find_all("div", {"data-cy": "l-card"})
                or soup.find_all("div", class_=lambda c: c and "card" in c.lower())
            )

            for item in listings:
                link_elem = item.find("a", href=True)
                if not link_elem:
                    continue

                raw_href = str(link_elem["href"])
                if not ("/d/oferta/" in raw_href or raw_href.endswith(".html")):
                    continue

                link = f"https://www.olx.ro{raw_href}" if raw_href.startswith("/") else raw_href
                ad_id = f"olx_{item.get('id') or raw_href.split('/')[-1]}"

                title_elem = item.find(["h4", "h6"])
                title = title_elem.text.strip() if (title_elem and title_elem.text.strip()) else link_elem.text.strip()
                if not title:
                    title = "iPhone"

                price_elem = item.find(["p", "span", "div"], attrs={"data-testid": "ad-price"})
                price_text = price_elem.text.strip() if price_elem else ""
                price = _parse_price(price_text)

                if price < MIN_PRICE or price > MAX_PRICE:
                    continue

                if not is_valid_iphone_listing(title):
                    continue

                if ad_id not in seen_listings:
                    print(f"[OLX NEW] {title} - {price} RON")
                    seen_listings[ad_id] = price
                    has_changes = True
                    send_discord_alert(title, price, link, platform="OLX.ro")
                else:
                    old_price = seen_listings[ad_id]
                    if 0 < price < old_price:
                        print(f"[OLX DROP] {title}: {old_price} -> {price} RON")
                        seen_listings[ad_id] = price
                        has_changes = True
                        send_discord_alert(title, price, link, platform="OLX.ro", is_price_drop=True, old_price=old_price)

        except Exception as e:
            print(f"[OLX ERROR:{query}] {e}")

    return has_changes


def _extract_vinted_title(card: Any) -> str:
    img = card.find("img", attrs={"data-testid": lambda v: bool(v and v.endswith("--image--img"))})
    if img and img.get("alt"):
        alt = str(img["alt"]).strip()
        title = re.split(
            r",\s*(?:brand:|condition:|size:|mărime:|stare:|marcă:|\d)",
            alt,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
        if title:
            return title

    title_elem = card.find(attrs={"data-testid": lambda v: bool(v and v.endswith("--description-title"))})
    if title_elem and title_elem.get_text(strip=True):
        return title_elem.get_text(strip=True)

    return "iPhone"


def check_vinted(seen_listings: dict[str, float]) -> bool:
    has_changes = False
    session = requests.Session()

    for query in SEARCH_QUERIES:
        try:
            catalog_url = (
                f"https://www.vinted.ro/catalog?"
                f"search_text={quote_plus(query)}&price_from={int(MIN_PRICE)}&price_to={int(MAX_PRICE)}&order=newest_first"
            )

            response = session.get(catalog_url, impersonate="chrome", timeout=15)
            print(f"[VINTED:{query}] Status: {response.status_code}")
            if response.status_code != 200:
                continue

            soup = BeautifulSoup(response.text, "html.parser")
            cards = soup.find_all("div", attrs={"data-testid": "grid-item"})

            for card in cards:
                link_elem = card.find("a", href=lambda h: bool(h and "/items/" in h))
                if not link_elem:
                    continue

                raw_href = str(link_elem["href"]).split("?")[0]
                id_match = re.search(r"/items/(\d+)", raw_href)
                if not id_match:
                    continue

                item_id = id_match.group(1)
                ad_id = f"vinted_{item_id}"
                url = f"https://www.vinted.ro{raw_href}" if raw_href.startswith("/") else raw_href

                title = _extract_vinted_title(card)

                price_elem = card.find(attrs={"data-testid": lambda v: bool(v and v.endswith("--price-text"))})
                price_amount = _parse_price(price_elem.get_text(strip=True)) if price_elem else 0.0

                if price_amount < MIN_PRICE or price_amount > MAX_PRICE:
                    continue

                if not is_valid_iphone_listing(title):
                    continue

                if ad_id not in seen_listings:
                    print(f"[VINTED NEW] {title} - {price_amount} RON")
                    seen_listings[ad_id] = price_amount
                    has_changes = True
                    send_discord_alert(title, price_amount, url, platform="Vinted")
                else:
                    old_price = seen_listings[ad_id]
                    if 0 < price_amount < old_price:
                        print(f"[VINTED DROP] {title}: {old_price} -> {price_amount} RON")
                        seen_listings[ad_id] = price_amount
                        has_changes = True
                        send_discord_alert(title, price_amount, url, platform="Vinted", is_price_drop=True, old_price=old_price)

        except Exception as e:
            print(f"[VINTED ERROR:{query}] {e}")

    return has_changes


if __name__ == "__main__":
    seen_listings = load_seen_listings()

    olx_changed = check_olx(seen_listings)
    vinted_changed = check_vinted(seen_listings)

    if olx_changed or vinted_changed:
        save_seen_listings(seen_listings)
