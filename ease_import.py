"""Leitura de arquivos do EASE Focus 3: projeto (.fc3) e relatório em PDF."""
import html, re, zlib
from pathlib import Path
import numpy as np
from PIL import Image

def _f(v, d=0.0):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return d

# ------------------------------------------------------------------ .fc3
def read_fc3(path):
    data = Path(path).read_bytes()
    xml = png = None
    for m in re.finditer(b"\x1f\x8b\x08\x00", data):
        try:
            raw = zlib.decompressobj(31).decompress(data[m.start():])
        except Exception:
            continue
        if xml is None and b"Project.SoundSourcesManager" in raw[:2_000_000]:
            xml = raw.decode("utf-8", "replace")
        elif png is None and raw[:8] == b"\x89PNG\r\n\x1a\n":
            png = raw
    if xml is None:
        raise ValueError("Arquivo .fc3 não reconhecido (bloco do projeto não encontrado).")
    
    blocks = re.split(r'(?=<SOAP-ENC:Array id="ref-\d+" SOAP-ENC:arrayType="xsd:anyType\[\d+\]">)', xml)
    arrs = [b for b in blocks if b.startswith("<SOAP-ENC:Array")][:2]
    item = re.compile(r"<item ([^>]*?)(?:/>|>([^<]*)</item>)")
    keys = [v for _, v in item.findall(arrs[0])]
    byid = dict(re.findall(r'<item id="(ref-\d+)" xsi:type="SOAP-ENC:string">([^<]*)</item>', xml))
    D = {}
    for k, (attr, v) in zip(keys, item.findall(arrs[1])):
        h = re.search(r'href="#(ref-\d+)"', attr)
        D[k] = html.unescape(byid.get(h.group(1), "") if h else v)
    
    ox, oy = _f(D.get("Project.Origin.X")), _f(D.get("Project.Origin.Y"))
    g = lambda k, d=None: D.get(k, d)
    sources = []
    n_src = 1 + max([int(i) for i in re.findall(r"SoundSource\[(\d+)\]", " ".join(keys))] or [-1])
    for i in range(n_src):
        p = f"Project.SoundSourcesManager.SoundSource[{i}]."
        s = dict(name=g(p + "Label", f"Fonte {i}"), kind=g(p + "Type", "Loudspeaker"),
                 x=_f(g(p + "Position.X")) - ox, y=_f(g(p + "Position.Y")) - oy, z=_f(g(p + "Position.Z")),
                 hor=_f(g(p + "Orientation.Hor")), ver=_f(g(p + "Orientation.Ver")))
        if s["kind"].lower().startswith("linearray") or g(p + "Rigging.BoxCount"):
            nb = int(_f(g(p + "Rigging.BoxCount")))
            s["kind"] = "array"
            s["model"] = g(p + "Rigging.Box[0].Key", "?")
            s["splays"] = [round(np.degrees(_f(g(p + f"Rigging.Connector[{j}].Angle"))), 2) for j in range(nb)]
        else:
            s["kind"] = "box"
            s["model"] = re.sub(r"^key", "", g(p + "BoxTypeKey", "?"))
        sources.append(s)
    
    zones, receivers = [], []
    for i in range(int(_f(g("Project.AudienceZoneManager.Count")))):
        p = f"Project.AudienceZoneManager.Zone[{i}]."
        cx, cy = _f(g(p + "X")) - ox, _f(g(p + "Y")) - oy
        dx, dy = _f(g(p + "Depth")), _f(g(p + "Width"))
        z0 = _f(g(p + "Area[0].Z1"))
        name = g(p + "Label", f"Zona {i}")
        typ = "stage" if re.search(r"palco|stage|cena|scene", name, re.I) else ("elevated" if z0 > 0 else "floor")
        zones.append(dict(name=name, type=typ, x0=cx - dx / 2, x1=cx + dx / 2, y0=cy - dy / 2, y1=cy + dy / 2, z=z0))
        for j in range(int(_f(g(p + "Area[0].AnchoredReceiversCount")))):
            q = p + f"Area[0].AnchoredReceiver[{j}]."
            receivers.append(dict(n=int(_f(g(q + "Number"), j + 1)), x=_f(g(q + "PositionX")) - ox,
                                  y=_f(g(q + "PositionY")) - oy, z=_f(g(q + "PositionZ"), 1.7), zone=name))
    receivers.sort(key=lambda r: r["n"])
    
    plan = None
    if png and g("Project.LayoutBitmap.IsEmpty") == "0":
        pa = (_f(g("Project.LayoutBitmap.PointA.X")), _f(g("Project.LayoutBitmap.PointA.Y")))
        pb = (_f(g("Project.LayoutBitmap.PointB.X")), _f(g("Project.LayoutBitmap.PointB.Y")))
        dist = _f(g("Project.LayoutBitmap.Distance"))
        real = (_f(g("Project.LayoutBitmap.RealPositionPointA.X")), _f(g("Project.LayoutBitmap.RealPositionPointA.Y")))
        px = np.hypot(pb[0] - pa[0], pb[1] - pa[1])
        if px > 0 and dist > 0:
            plan = dict(png=png, m_per_px=dist / px, ax=pa[0], ay=pa[1], real=real)
    return dict(sources=sources, zones=zones, receivers=receivers, plan=plan, origin=(ox, oy), temperature=g("Project.Temperature"))

# ------------------------------------------------------------ relatório PDF
def read_report(path):
    from pypdf import PdfReader
    text = "\n".join((p.extract_text() or " ") for p in PdfReader(path).pages)
    info = {}
    for k, pat in dict(title=r"Título:\s*(.+)", date=r"Data:\s*(.+)", author=r"Autor:\s*(.+)",
                       company=r"Empresa:\s*(.+)", mapping=r"Mapeamento:\s*(.+)",
                       mean=r"Média:\s*([\d.,]+ dB)").items():
        m = re.search(pat, text)
        info[k] = m.group(1).strip() if m else " "
    
    proc = {}
    for sec in re.split(r"\n\s*\d+\s+Fonte Sonora - ", text)[1:]:
        name = sec.split("\n", 1)[0].strip()
        gm, dm = re.search(r"Ganho:\s*(-?[\d.,]+)\s*dB", sec), re.search(r"Atraso:\s*([\d.,]+)\s*ms", sec)
        proc.setdefault(name, dict(gain=_f(gm.group(1)) if gm else 0.0, delay=_f(dm.group(1)) if dm else 0.0))
    return info, proc

# ------------------------------------------------- mapa de SPL (digitalização)
def _groups(idx, gap=2):
    out, cur = [], []
    for i in idx:
        if cur and i - cur[-1] > gap:
            out.append(float(np.mean(cur)))
            cur = []
        cur.append(i)
    if cur:
        out.append(float(np.mean(cur)))
    return out

def _fits(centers, edges, tol=3.0):
    res = []
    for i, c1 in enumerate(centers):
        for c2 in centers[i + 1:]:
            for j, e1 in enumerate(edges):
                for e2 in edges[j + 1:]:
                    if e2 - e1 < 3: continue
                    a = (c2 - c1) / (e2 - e1)
                    if not 3 < a < 40: continue
                    b = c1 - a * e1
                    sc = sum(min(abs(a * e + b - c) for c in centers) < tol for e in edges)
                    res.append((sc, a, b))
    res.sort(key=lambda t: -t[0])
    return res[:12]

def digitize_map(path, zones, lo_label=80.0, hi_label=108.0, step=0.5):
    from pypdf import PdfReader
    cands = []
    for im in PdfReader(path).pages[0].images:
        try:
            pil = im.image.convert("RGB")
        except Exception:
            continue
        if pil.width >= 500 and pil.width / pil.height > 1.5:
            cands.append(pil)
    if not cands:
        return None, "imagem do mapa não encontrada na página 1 do relatório"
    
    img = np.array(max(cands, key=lambda p: p.height)).astype(float)
    H, W, _ = img.shape
    sat = img.max(2) - img.min(2)
    x_lo = int(W * 0.8)
    colcnt = (sat[:, x_lo:] > 150).sum(0)
    bar_cols = np.where(colcnt >= 0.2 * H)[0] + x_lo
    if len(bar_cols) == 0:
        return None, "barra de cores não encontrada"
    
    xb = int(np.median(bar_cols))
    rows = np.where(sat[:, xb] > 150)[0]
    y0, y1 = int(rows.min()), int(rows.max())
    best_t = []
    for xt in range(int(bar_cols.min()) - 8, int(bar_cols.min())):
        dk = np.where(img[:, xt].sum(1) < 250)[0]
        g_ = _groups(dk, 1)
        if len(g_) > len(best_t):
            best_t = g_
    if len(best_t) < 2:
        return None, "marcas da escala não encontradas"
    
    t_hi, t_lo = min(best_t), max(best_t)
    db_of_y = lambda y: hi_label - (y - t_hi) / (t_lo - t_hi) * (hi_label - lo_label)
    ys = np.arange(y0 + 2, y1 - 1)
    pal, pal_db = img[ys, xb, :], db_of_y(ys)
    
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    teal = (r < 90) & (g > 60) & (g < 140) & (b > 80) & (b < 170) & (b > r + 25)
    cx = _groups(np.where(teal[:, : x_lo].sum(0) >= 0.25 * H)[0])
    cy = _groups(np.where(teal[:, : x_lo].sum(1) >= 0.12 * W)[0])
    ex = sorted({round(v, 2) for z in zones for v in (z["x0"], z["x1"])})
    ey = sorted({-round(v, 2) for z in zones for v in (z["y0"], z["y1"])})
    fx, fy = _fits(cx, ex), _fits(cy, ey)
    combo = [(sx + sy, ax, bx, ay, by) for sx, ax, bx in fx for sy, ay, by in fy if 0.75 < ay / ax < 1.33]
    if not combo or max(combo)[0] < 5:
        return None, "não consegui alinhar o mapa às zonas (poucos contornos reconhecidos)"
    
    _, ax, bx, ay, by = max(combo)
    mz = [z for z in zones if z["type"] != "stage"]
    X0, X1 = min(z["x0"] for z in mz), max(z["x1"] for z in mz)
    Y0, Y1 = min(z["y0"] for z in mz), max(z["y1"] for z in mz)
    nx, ny = int((X1 - X0) / step) + 1, int((Y1 - Y0) / step) + 1
    gx, gy = X0 + np.arange(nx) * step, Y0 + np.arange(ny) * step
    mask = np.zeros((ny, nx), bool)
    for z in mz:
        mask |= ((gx[None, :] >= z["x0"]) & (gx[None, :] <= z["x1"]) & (gy[:, None] >= z["y0"]) & (gy[:, None] <= z["y1"]))
    jj, ii = np.nonzero(mask)
    
    Xs = np.clip(gx[ii], X0 + 0.4, X1 - 0.4)
    Ys = np.clip(gy[jj], Y0 + 0.4, Y1 - 0.4)
    px = np.rint(ax * Xs + bx).astype(int)
    py = np.rint(ay * (-Ys) + by).astype(int)
    offs = [(dy_, dx_) for dy_ in (-1, 0, 1) for dx_ in (-1, 0, 1)]
    blk = np.stack([img[np.clip(py + dy_, 0, H - 1), np.clip(px + dx_, 0, W - 1)] for dy_, dx_ in offs], 1)
    pal_s, db_s = pal[::3], pal_db[::3]
    
    def nearest(alpha, sub=None):
        cand = alpha * pal_s + (1 - alpha) * 255
        bl = blk if sub is None else blk[sub]
        d = np.empty((len(bl), len(pal_s)))
        out_d, out_i = np.empty(len(bl)), np.empty(len(bl), int)
        for s0 in range(0, len(bl), 1500):
            c = bl[s0:s0 + 1500]
            dd = np.sqrt(((c[:, :, None, :] - cand[None, None, :, :]) ** 2).sum(3))
            m9 = dd.min(2)
            k = m9.argmin(1)
            out_d[s0:s0 + 1500] = m9[np.arange(len(c)), k]
            out_i[s0:s0 + 1500] = dd[np.arange(len(c)), k].argmin(1)
        return out_d, out_i
    
    sub = np.random.default_rng(0).choice(len(blk), min(2500, len(blk)), replace=False)
    alpha = min(np.arange(0.4, 1.001, 0.05), key=lambda a: np.median(nearest(a, sub)[0]))
    dist, idx = nearest(alpha)
    vals = np.full((ny, nx), np.nan)
    ok = dist < 22
    vals[jj[ok], ii[ok]] = db_s[idx[ok]]
    
    v = vals.copy()
    for _ in range(60):
        hole = np.isnan(v) & mask
        if not hole.any(): break
        p = np.pad(v, 1, constant_values=np.nan)
        nb = np.stack([p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:], p[:-2, :-2], p[:-2, 2:], p[2:, :-2], p[2:, 2:]])
        cnt, s_ = (~np.isnan(nb)).sum(0), np.nansum(nb, 0)
        fill = hole & (cnt >= 2)
        v[fill] = s_[fill] / cnt[fill]
    
    p = np.pad(v, 1, mode="edge")
    sm = np.nanmean(np.stack([p[a:a + ny, b:b + nx] for a in range(3) for b in range(3)]), 0)
    v = np.where(mask & ~np.isnan(v), 0.5 * v + 0.5 * sm, np.nan)
    good = ~np.isnan(v)
    msg = (f"mapa digitalizado: {ok.mean() * 100:.0f}% das células lidas direto, transparência {alpha:.2f}, "
           f"média {np.nanmean(v):.1f} dB")
    return dict(grid=v, x0=X0, y0=Y0, step=step, lo=float(pal_db.min()), hi=float(pal_db.max()),
                pal=pal_s.astype(np.uint8), pal_db=db_s, mean=float(np.nanmean(v)), std=float(np.nanstd(v[good]))), msg
