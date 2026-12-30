"""EDT DFGSM2 personnalisé. Usage : python edt.py [--full]"""
import json, re, sys, hashlib, unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# ---------- CONFIG ----------
URL = "http://planning.medecine.univ-paris-diderot.fr/hp/invite"
S2_DEBUT, S2_FIN = date(2027, 1, 4), date(2027, 7, 4)   # à ajuster
ANNEE_UNIV = 2026
TD, ANGLAIS, PARCOURS, PBL = 18, "18b", 2, 1
ANGLAIS_PROF, ANGLAIS_SALLE = "abshilava", "B.ED 263"
EXCLURE = []   # regex (sans accents) des cours à masquer, ex : [r"cardio"]
# ----------------------------

MOIS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
CACHE, SITE = Path("cache.json"), Path("public")

def norm(s):
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()

def classer(ev):
    """Retourne 'oui', 'doute' (affiché mais signalé) ou 'non'."""
    t = norm(" ".join([ev["ue"], ev["memo"], ev["type"], *ev["groups"]]))
    gr = {int(n) for g in ev["groups"] for n in re.findall(r"^gr\s*0*(\d+)", norm(g))}
    if any(re.search(x, t) for x in EXCLURE):
        return "non"
    p = {int(n) for n in re.findall(r"parc(?:ours)?\s*(\d)", t)}
    if p and PARCOURS not in p:
        return "non"
    if re.search(r"\bpir\b", t):
        return "oui"          # créneau PIR commun, matière détaillée ailleurs
    if re.search(r"anglais|english", t):
        sub = {a + b for a, b in re.findall(r"dmgr\s*0*(\d+)\s*([ab])\b", t)}
        if sub:
            return "oui" if ANGLAIS in sub else "non"
        return "oui" if ANGLAIS_PROF in t else "non"  # groupes nominatifs
    if re.search(r"\bpbl\b", t):
        return "oui" if PARCOURS in p else "doute"
    return "oui" if not gr or TD in gr else "non"

# note sur chaque cours la couleur de fond la plus étendue affichée par la fac
COULEURS = """() => document.querySelectorAll('.EmploiDuTemps_Element').forEach(el => {
  let best = '', aire = 0;
  for (const x of [el, ...el.querySelectorAll('*')]) {
    const c = getComputedStyle(x).backgroundColor, a = x.offsetWidth * x.offsetHeight;
    if (c !== 'rgba(0, 0, 0, 0)' && c !== 'rgb(255, 255, 255)' && a > aire) { best = c; aire = a; }
  }
  el.dataset.bg = best;
})"""

# repère les onglets « 1 2 3 » des cours superposés
ONGLETS = """() => {
  document.querySelectorAll('[data-onglet]').forEach(x => x.removeAttribute('data-onglet'));
  let n = 0;
  document.querySelectorAll('.conteneur-multiple, .conteneur-multiple *').forEach(x => {
    if (!x.children.length && /^[1-9]$/.test(x.textContent.trim()) && !x.closest('.EmploiDuTemps_Element:not(.conteneur-multiple)'))
      x.dataset.onglet = n++;
  });
  return n;
}"""

def lire(page, cache):
    """Lit la semaine affichée, puis ouvre chaque onglet de cours superposés."""
    def visible():
        page.evaluate(COULEURS)
        return parser(page.content())
    evs = visible()
    n = page.evaluate(ONGLETS)
    bloc = page.locator(".conteneur-multiple")
    if bloc.count():       # échantillon pour diagnostiquer si un cours manque encore
        cache["debug"] = dict(onglets=n, html=bloc.first.evaluate("x => x.parentElement.outerHTML")[:6000])
    for k in range(n):
        page.evaluate(ONGLETS)
        onglet = page.locator(f'[data-onglet="{k}"]')
        if onglet.count():
            onglet.click(force=True)
            page.wait_for_timeout(500)
            evs += visible()
    uniques = {json.dumps({**e, "couleur": ""}, sort_keys=True): e for e in evs}
    return list(uniques.values())

def parser(html):
    from bs4 import BeautifulSoup
    out = []
    for el in BeautifulSoup(html, "html.parser").select(".EmploiDuTemps_Element"):
        if "conteneur-multiple" in el.get("class", []):
            continue
        sr = el.select_one(".sr-only")
        m = re.search(r"cours du (.+?) de (\d{1,2}) heures? (\d\d) a (\d{1,2}) heures? (\d\d)",
                      norm(sr.get_text(" ")) if sr else "")
        d = m and re.search(r"(\d{1,2})(?:er)?\s+(" + "|".join(MOIS) + ")", m[1])
        if not d:
            continue
        mois = MOIS.index(d[2]) + 1
        jour = date(ANNEE_UNIV + (mois < 9), mois, int(d[1]))
        links = [p.get_text(strip=True) for p in el.select('p[role="link"]')]
        salles = [x for x in links if re.search(r"(?i)^b\.|amphi|\bed\b|salle|stage|moodle|distanciel", x)]
        groups = [x for x in links if x not in salles]
        ue, profs = "", []
        for div in el.select(".contenu:not(.contenuMemo)"):
            txt = "".join(div.find_all(string=True, recursive=False)).strip()
            if re.match(r"(?i)l2-|dfgsm\s*-", txt):
                ue = txt
            elif txt and txt not in links and txt not in ("Cours", "ED", "Stage", "Support Moodl"):
                profs.append(txt)
        memo = el.select_one(".contenuMemo")
        memo = (memo.get("title") or memo.get_text(" ", strip=True)) if memo else ""
        coul = el.select_one(".blocCouleur")
        tds = [g for g in groups if re.match(r"(?i)gr\s*\d", g)]
        if len(tds) > 1 and len(tds) == len(salles):     # salles dans l'ordre des groupes
            for g, sal in list(zip(tds, salles)):
                if re.match(rf"(?i)gr\s*0*{TD}(?!\d)", g):
                    salles = [sal]
        if "anglais" in norm(ue) and ANGLAIS_SALLE in salles and any(
                norm(g).replace(" ", "") == f"dmgr{ANGLAIS}" for g in groups):
            salles = [ANGLAIS_SALLE]
        out.append(dict(date=jour.isoformat(), debut=f"{int(m[2]):02}:{m[3]}", fin=f"{int(m[4]):02}:{m[5]}",
            ue=ue or "Enseignement", memo=memo, groups=groups, salle=", ".join(salles),
            profs=", ".join(dict.fromkeys(profs)),
            couleur=el.get("data-bg", ""), type=coul.parent.get_text(strip=True) if coul else "",
            rattrapage=bool(el.select_one(".bandeau-rattr"))))
    return out

def lundi(iso):
    d = date.fromisoformat(iso)
    return (d - timedelta(d.weekday())).isoformat()

def scraper(cache, full):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": 2600, "height": 2000})
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        box = page.locator('input[id*="bouton_Edit"]').first
        box.click()
        page.keyboard.press("Control+A")
        page.keyboard.type("DFGSM2", delay=100)
        page.locator('.liste-as-options div[role="option"]').filter(has_text="L2").filter(
            has_text="DFGSM2").first.dispatch_event("click")
        page.locator('.calendrier-jour[id*="_j_"]').first.wait_for(state="attached")
        page.wait_for_timeout(3000)
        ids = page.locator('.calendrier-jour[id*="_j_"]').evaluate_all("e => e.map(x => x.id)")

        today = date.today()
        debut = max(S2_DEBUT, today - timedelta(today.weekday())).isoformat()
        fin = (date.fromisoformat(debut) + timedelta(weeks=4)).isoformat()
        connus = cache["index"]           # id du bouton -> lundi
        if not full and connus:
            ids = [i for i in ids if debut <= connus.get(i, "") < fin]

        vus = set()
        for i in ids:
            page.locator(f'[id="{i}"]').click(force=True)
            for _ in range(8):           # attend que la grille change
                page.wait_for_timeout(1000)
                evs = parser(page.content())
                sem = lundi(evs[0]["date"]) if evs else None
                if sem not in vus:
                    break
            if not sem or sem in vus:
                continue                 # semaine vide : on garde le cache
            vus.add(sem)
            connus[i] = sem
            evs = lire(page, cache)
            if S2_DEBUT.isoformat() <= sem <= S2_FIN.isoformat():
                cache["semaines"][sem] = evs
                print("ok", sem, len(evs))
        b.close()
    if not vus:
        sys.exit("Aucune semaine lue : cache et site conservés tels quels.")

def filtrer(cache):
    res = {}
    for evs in cache["semaines"].values():
        for e in evs:
            s = classer(e)
            if s != "non":
                res[json.dumps(e, sort_keys=True)] = {**e, "doute": s == "doute"}
    return sorted(res.values(), key=lambda e: (e["date"], e["debut"]))

def ics(events):
    esc = lambda s: s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    L = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//edt-dfgsm2//FR"]
    for e in events:
        t = lambda h: e["date"].replace("-", "") + "T" + h.replace(":", "") + "00"
        uid = hashlib.sha1(json.dumps(e, sort_keys=True).encode()).hexdigest()
        titre = ("[?] " if e["doute"] else "") + e["ue"]
        L += ["BEGIN:VEVENT", f"UID:{uid}@edt", f"DTSTAMP:{stamp}",
              f"DTSTART;TZID=Europe/Paris:{t(e['debut'])}", f"DTEND;TZID=Europe/Paris:{t(e['fin'])}",
              f"SUMMARY:{esc(titre)}", f"LOCATION:{esc(e['salle'])}",
              f"DESCRIPTION:{esc(e['memo'] + chr(10) + e['profs'])}", "END:VEVENT"]
    return "\r\n".join(L + ["END:VCALENDAR", ""])

def generer(cache):
    events = filtrer(cache)
    SITE.mkdir(exist_ok=True)
    semaines, d = [], S2_DEBUT
    while d <= S2_FIN:
        semaines.append(d.isoformat()); d += timedelta(7)
    data = json.dumps(dict(semaines=semaines, events=events, lues=list(cache["semaines"]),
                           maj=datetime.now().strftime("%d/%m/%Y %H:%M")), ensure_ascii=False)
    html = Path("page.html").read_text("utf-8").replace("__DATA__", data.replace("<", "\\u003c"))
    (SITE / "index.html").write_text(html, "utf-8")
    (SITE / "edt.ics").write_text(ics(events), "utf-8")

if __name__ == "__main__":
    cache = json.loads(CACHE.read_text("utf-8")) if CACHE.exists() else {"index": {}, "semaines": {}}
    scraper(cache, cache.get("v") != 2 or "--full" in sys.argv or not cache["index"] or date.today().weekday() == 6)
    cache["v"] = 2
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), "utf-8")
    generer(cache)
