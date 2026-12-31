"""Holt den GTI-Plan, die Zonen (#GTI-ZONEN) und die Abend-Ergebnisse aus dem öffentlichen Telegram-Kanal
(Web-Vorschau t.me/s/GoldTradingInsights) und schreibt plan.json und archive.json.
Läuft als GitHub Action. Telegram bleibt die Quelle: Was dort gepostet wird, erscheint in der App."""
import json, re, sys, urllib.request
from datetime import date
from bs4 import BeautifulSoup

CH = "GoldTradingInsights"
WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (GTI-App Sync)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def messages(html):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for m in soup.select("div.tgme_widget_message[data-post]"):
        t = m.select_one("div.tgme_widget_message_text")
        if not t:
            continue
        for br in t.find_all("br"):
            br.replace_with("\n")
        post = m["data-post"]
        out.append({"id": int(post.split("/")[-1]), "url": "https://t.me/" + post, "text": t.get_text()})
    return sorted(out, key=lambda x: x["id"])

def load_all():
    msgs = {}
    html = fetch(f"https://t.me/s/{CH}")
    for m in messages(html):
        msgs[m["id"]] = m
    # eine Seite ältere Beiträge dazu, damit Abend-Checks nicht fehlen
    if msgs:
        try:
            for m in messages(fetch(f"https://t.me/s/{CH}?before={min(msgs)}")):
                msgs[m["id"]] = m
        except Exception as e:
            print("ältere Seite nicht geladen:", e)
    return [msgs[k] for k in sorted(msgs)]

PLAN_RE = re.compile(r"#GTI-PLAN\s+\d{4}-\d{2}-\d{2}[^\n]*")
ERG_RE = re.compile(r"#GTI-ERGEBNIS\s+(\d{4}-\d{2}-\d{2})\s*\|\s*([^\n]+)")
HEAD_RE = re.compile(r"ABENDS GEPR(?:Ü|UE)FT\s*·?\s*\w*\.?\s*(\d{2})\.(\d{2})\.(\d{4})")


ZHEAD_RE = re.compile(r"#GTI-ZONEN\s+\S+\s+(\d{4})[.\-](\d{2})[.\-](\d{2})\s+(\d{1,2}:\d{2})")
ZLINE_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?\s*\|\s*(.+?)\s*\|\s*(\d+)\s*x", re.I)

def parse_zones(text):
    """#GTI-ZONEN-Beitrag (Text aus dem MT5-Skript) -> dict wie zones.json, sonst None."""
    h = ZHEAD_RE.search(text)
    if not h:
        return None
    km = re.search(r"Kurs:\s*([\d.]+)", text)
    price = float(km.group(1)) if km else None
    items = []
    for line in text.split("\n"):
        x = ZLINE_RE.match(line.strip())
        if not x:
            continue
        a = float(x.group(1)); b = float(x.group(2)) if x.group(2) else a; lab = x.group(3)
        tf = (re.search(r"H4/H1|H4|H1|M15", lab) or [""])[0] if re.search(r"H4/H1|H4|H1|M15", lab) else ""
        if re.search(r"Widerstand", lab, re.I): side = "r"
        elif re.search(r"Unterst", lab, re.I): side = "s"
        else: side = "r" if (price is not None and a > price) else "s"
        kind = re.search(r"Level|Swing|Key Zone", lab, re.I)
        items.append({"lo": min(a, b), "hi": max(a, b), "key": bool(re.search(r"Key Zone", lab, re.I)), "tf": tf,
                      "side": side, "kind": kind.group(0) if kind else "", "tests": int(x.group(4))})
    if not items:
        return None
    items.sort(key=lambda z: -z["hi"])
    return {"date": f"{h.group(1)}-{h.group(2)}-{h.group(3)}", "time": h.group(4), "price": price, "items": items}

def de_num(s):
    return float(s.replace(".", "").replace(",", ".").replace("−", "-").replace("–", "-"))

def parse_result(m):
    """Liefert Archiv-Eintrag aus einem Abend-Check oder None."""
    t = m["text"]
    e = ERG_RE.search(t)
    h = HEAD_RE.search(t)
    if not e and not h:
        return None
    if e:
        iso = e.group(1); val = e.group(2).strip()
        if re.search(r"kein", val, re.I):
            trade, pct = False, 0.0
        else:
            mm = re.search(r"[-+−]?\d+(?:[.,]\d+)?", val)
            if not mm:
                return None
            trade, pct = True, float(mm.group(0).replace(',', '.').replace('−', '-'))
    else:
        iso = f"{h.group(3)}-{h.group(2)}-{h.group(1)}"
        line = next((l for l in t.split("\n") if "Ergebnis heute" in l), "")
        if not line:
            return None
        if re.search(r"kein Trade", line, re.I):
            trade, pct = False, 0.0
        else:
            pm = re.search(r"([-+−]\s?\d+(?:,\d+)?)\s?%", line)
            em = re.search(r"([-+−]\s?\d+(?:,\d+)?)\s?€", line)
            if pm:
                trade, pct = True, de_num(pm.group(1).replace(" ", ""))
            elif em:
                trade, pct = True, de_num(em.group(1).replace(" ", "")) / 10
            else:
                return None
    y, mo, d = map(int, iso.split("-"))
    plan = ""
    pl = next((l for l in t.split("\n") if re.search(r"Plan A", l)), "")
    pm2 = re.search(r"(?:unter|über)\s+[\d.,]+", pl)
    if pm2:
        plan = "A " + ("Sell " if "unter" in pm2.group(0) else "Buy ") + pm2.group(0)
    erg = next((l for l in t.split("\n") if "Ergebnis heute" in l), "")
    txt = erg.split(":", 1)[-1].strip(" ➡️") if erg else ""
    return {"date": iso, "d": f"{d:02d}.{mo:02d}.", "wd": WD[date(y, mo, d).weekday()],
            "plan": plan or "Plan", "trade": trade, "pct": round(pct, 2), "txt": txt,
            "post": m["url"], "src": "telegram"}

def main():
    msgs = load_all()
    if not msgs:
        print("keine Beiträge gefunden"); sys.exit(0)
    changed = False
    # Plan
    plans = [(m, PLAN_RE.search(m["text"]).group(0).strip()) for m in msgs if PLAN_RE.search(m["text"])]
    if plans:
        m, line = plans[-1]
        try:
            old = json.load(open("plan.json", encoding="utf-8"))
        except Exception:
            old = {}
        new = {"line": line, "post": m["url"]}
        pdate = line.split()[1]
        if old.get("pause_until") and old["pause_until"] > pdate:
            new["pause_until"] = old["pause_until"]; new["note"] = old.get("note", "")
        if new != old:
            json.dump(new, open("plan.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            open("plan.json", "a").write("\n"); changed = True; print("Plan:", line)
    # Zonen (nur wenn im Kanal ein #GTI-ZONEN-Beitrag steht; neuerer Stand gewinnt, auch gegen Handeintrag)
    zs = [(m, parse_zones(m["text"])) for m in msgs if "#GTI-ZONEN" in m["text"]]
    zs = [(m, z) for m, z in zs if z]
    if zs:
        m, z = zs[-1]
        z["post"] = m["url"]; z["src"] = "telegram"
        try:
            oldz = json.load(open("zones.json", encoding="utf-8"))
        except Exception:
            oldz = {}
        if (z["date"], z["time"]) >= (oldz.get("date", ""), oldz.get("time", "")) and z != oldz:
            json.dump(z, open("zones.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            open("zones.json", "a").write("\n"); changed = True; print("Zonen:", z["date"], z["time"])
    # Archiv
    try:
        arch = json.load(open("archive.json", encoding="utf-8"))
    except Exception:
        arch = []
    by = {a["date"]: a for a in arch if a.get("date")}
    for m in msgs:
        r = parse_result(m)
        if not r:
            continue
        cur = by.get(r["date"])
        if cur and cur.get("src") == "manual":
            continue  # von Hand eingetragen hat Vorrang
        if cur != r:
            by[r["date"]] = r; changed = True; print("Ergebnis:", r["date"], r["pct"])
    if changed:
        arch = sorted(by.values(), key=lambda a: a["date"], reverse=True)
        json.dump(arch, open("archive.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        open("archive.json", "a").write("\n")
    print("geändert" if changed else "nichts Neues")

if __name__ == "__main__":
    main()
