"""Party-group votes on each law, from parliament.bg's per-sitting CSV "Гласуване по парламентарни групи".

A bill's "steno_hall" lists the sittings where it was debated at first and second reading. Each sitting has one
CSV with every vote of the day, by group. We keep the votes on the bill's own text (not procedures, not votes on
single MPs' amendment proposals) and match them to the bill by the words of its title.
Output: votes.json {law idMat: [{s: 1|2, d, tm, sub, g: [[group, for, against, abstained]]}]}.
"""
import csv, io, json, pathlib, re, sys, time, urllib.parse
import pbg

HERE = pathlib.Path(__file__).parent
OUT = HERE / "votes.json"
SITE = "https://www.parliament.bg"
HEAD = re.compile(r"^Номер \((\d+)\) ГЛАСУВАНЕ проведено на (\d\d)-(\d\d)-(\d{4}) (\d\d:\d\d) по тема (.*)$", re.S)
SKIP = re.compile(r"процедур|предложени[ея] от|предложения на|отлагане|оттегл|прекратяване на разискван|удължаване|"
                  r"включване в програмата|допускане в зала|по реда на чл", re.I)
PREFIX = re.compile(r"^(законопроект за|проект(?:о)? ?за)\s+(изменение и допълнение на|изменение на|допълнение на|"
                    r"ратифициране на|ратификация на)?\s*", re.I)
STOP = {"закона", "закон", "законопроект", "изменение", "допълнение", "кодекса", "кодекс", "република", "българия",
        "между", "относно", "ратифициране", "ратификация", "споразумение", "споразумението", "както", "други", "на", "за", "и"}


def stems(text, n=12):
    t = text.lower().replace("ё", "е").replace("\xad", "")
    m = re.match(r"общ (?:закон)?о?проект\b.*?\b(законопроект\w*\s+за\s.*?)(?:,\s*№|$)", t)   # merged bill: the subject is inside
    if m:
        t = m[1]
    t = PREFIX.sub("", re.sub(r"^законопроекти\b", "законопроект", t))
    t = re.sub(r"[^\wа-я ]", " ", t)
    return [w[:5] for w in t.split() if len(w) > 3 and w not in STOP][:n]


def sitting(sid):
    """All votes of one sitting: [(n, date, time, subject, [[group, for, against, abst]])]."""
    meta = pbg.cached(f"pl-sten_{sid}", lambda: pbg._req(f"{pbg.API}/pl-sten/{sid}"))
    if not meta:
        return []
    gf = [f for f in meta.get("files") or [] if "групи" in (f.get("Pl_StenDname") or "") and f.get("Pl_StenDfile")]
    pick = next((f for f in gf if f["Pl_StenDfile"].lower().endswith(".csv")), None) or \
        next((f for f in gf if f["Pl_StenDfile"].lower().endswith(".xlsx")), None)
    if not pick:
        return []
    pdf = next((f["Pl_StenDfile"] for f in gf if f["Pl_StenDfile"].lower().endswith(".pdf")), pick["Pl_StenDfile"])
    ext = pick["Pl_StenDfile"].rsplit(".", 1)[-1].lower()
    p = pbg.RAW / f"gv_{sid}.{ext}"
    if not p.exists():
        time.sleep(0.4)
        try:
            p.write_bytes(pbg.open_url(SITE + urllib.parse.quote(pick["Pl_StenDfile"]), 60).read())
        except Exception as e:
            print("  vote file failed", sid, e, file=sys.stderr)
            return []
    return parse(rows_of(p), pdf)


def rows_of(p):
    """The file as a list of rows of strings, whatever its format."""
    if p.suffix == ".xlsx":   # only some 2021-22 sittings lack a CSV; the weekly update never needs this
        try:
            import openpyxl
        except ImportError:
            return []
        ws = openpyxl.load_workbook(p, read_only=True, data_only=True).active
        return [["" if c is None else str(c) for c in r] for r in ws.iter_rows(values_only=True)]
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1251", "replace")      # 2021-22 files
    delim = ";" if text.count(";") > text.count(",") else ","
    return [r for r in csv.reader(io.StringIO(text, newline=""), delimiter=delim) if r]


def parse(rows, pdf):
    """Two layouts: one row per group with the vote repeated in each row (NAME column), or a block per vote."""
    out, by = [], {}
    if rows and "NAME" in rows[0]:
        ni = rows[0].index("NAME"); fi = ni + (2 if "NUMBER" in rows[0] else 1)   # older files have no NUMBER column
        for r in rows[1:]:
            m = HEAD.match((r[0] if r else "").strip())
            if not m or len(r) <= fi + 2:
                continue
            n = int(m[1])
            if n not in by:
                by[n] = (n, f"{m[4]}-{m[3]}-{m[2]}", m[5], " ".join(m[6].split()), [], pdf)
                out.append(by[n])
            try:
                by[n][4].append([" ".join(r[ni].split()), int(float(r[fi] or 0)), int(float(r[fi + 1] or 0)), int(float(r[fi + 2] or 0))])
            except ValueError:
                pass
        return out
    cur = None
    for r in rows:
        c0 = " ".join((r[0] or "").split()) if r else ""
        m = HEAD.match(c0)
        if m:
            cur = (int(m[1]), f"{m[4]}-{m[3]}-{m[2]}", m[5], " ".join(m[6].split()), [], pdf)
            out.append(cur)
            continue
        if c0.startswith("Номер ("):
            cur = None
            continue
        if cur is None or not c0 or c0 in ("ПГ", "Общо:") or len(r) < 4:
            continue
        try:
            cur[4].append([c0, int(float(r[1] or 0)), int(float(r[2] or 0)), int(float(r[3] or 0))])
        except ValueError:
            pass
    return out


def stage(sub, hall_stage):
    tail = (re.split(r"\s[–-]\s", sub, maxsplit=1) + [""])[1].lower()
    for s in (tail, sub.lower()):
        if "второ гласуване" in s:
            return 2
        if "първо гласуване" in s:
            return 1
    return hall_stage


def law_votes(bill_ids, title):
    """Votes on the text of a law's bill(s). bill_ids: the bill that became law plus any merged into it."""
    want = stems(title, 8)   # topics are cut at ~250 characters, so only the title's first words count
    if len(want) < 1:
        return []
    halls, who = {}, set()   # sitting -> stages this law's bills were voted at; words naming their sponsors
    for b in bill_ids:
        d = pbg.bill(b) or {}
        for h in d.get("steno_hall") or []:
            st = {"зала първо гласуване": 1, "зала второ гласуване": 2}.get(h.get("L_Act_St2_name"))
            if h.get("Pl_Sten_id") and st:
                halls.setdefault(h["Pl_Sten_id"], set()).add(st)
        who |= {(m.get("A_ns_MPL_Name3") or "").lower()[:5] for m in d.get("imp_list") or []} - {""}
        if d.get("imp_list_min"):
            who.add("министерски съвет")
        if d.get("L_Act_sign"):
            who.add(d["L_Act_sign"])
    found = []
    for sid, hs in sorted(halls.items()):
        votes = sitting(sid)
        scored = []
        for n, d, tm, sub, g, pdf in votes:
            law_part = re.split(r"\s[–-]\s", sub, maxsplit=1)[0]
            have = set(stems(law_part, 40))
            score = sum(w in have for w in want) / len(want)
            scored.append((score, n, d, tm, sub, g, pdf))
        best = max([s[0] for s in scored], default=0)
        if best < 0.75:
            continue
        for score, n, d, tm, sub, g, pdf in scored:
            rest = re.split(r"\s[–-]\s", sub, maxsplit=1)
            tail = rest[1] if len(rest) > 1 else ""   # what was voted on; the law's own title may contain any word
            if score < best - 1e-9 or SKIP.search(tail) or not g:
                continue
            st = stage(sub, next(iter(hs)) if len(hs) == 1 else None)
            if st not in hs:
                continue   # e.g. a first-reading vote on a rival bill held during this law's second reading
            lo = sub.lower()
            if "вносител" in lo and not any(w in lo for w in who):
                continue   # first-reading vote on another bill on the same subject
            found.append({"s": st, "d": d, "tm": tm, "n": n, "src": pdf, "sub": rest[1] if len(rest) > 1 else "", "g": g})
    # a re-vote ("прегласуване") replaces the vote it repeats
    keep = []
    for v in found:
        if "прегласуване" in v["sub"].lower():
            base = re.sub(r"\s*-?\s*прегласуване.*$", "", v["sub"], flags=re.I).strip()
            keep = [k for k in keep if not (k["s"] == v["s"] and k["sub"].strip() == base)]
            v["sub"] = base
        keep.append(v)
    return keep


def run(laws, only=None):
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    out = dict(old)
    todo = [l for l in laws if l.get("bill_id") and (str(l["idMat"]) in only if only is not None else str(l["idMat"]) not in old)]

    def one(l):
        try:
            return str(l["idMat"]), law_votes([l["bill_id"]] + [m["id"] for m in l.get("merged_from", [])], l.get("bill_title") or l["title"])
        except Exception as e:
            print("  votes failed", l["idMat"], type(e).__name__, e, file=sys.stderr)
            return str(l["idMat"]), None

    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(3) as ex:   # three requests at a time: gentle on parliament.bg
        for i, (k, v) in enumerate(ex.map(one, todo)):
            if v is not None:
                out[k] = v
            if i % 25 == 0:
                print(f"  votes {i}/{len(todo)}", file=sys.stderr)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return out


if __name__ == "__main__":
    laws = json.loads((HERE / "laws.json").read_text(encoding="utf-8"))
    run(laws)
