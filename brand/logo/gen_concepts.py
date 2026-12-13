"""Generate ATLAS logo concepts (black, 256-high canvases)."""
import math, os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "concepts")
os.makedirs(OUT, exist_ok=True)


def f(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


def pt(cx, cy, r, deg):
    a = math.radians(deg)
    return cx + r * math.cos(a), cy + r * math.sin(a)


def svg(name, title, w, body, h=256):
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
         f'role="img" aria-labelledby="title"><title id="title">{title}</title>\n{body}\n</svg>\n')
    with open(os.path.join(OUT, name), "w") as fh:
        fh.write(s)


# ---------- shared wordmark: monoline geometric caps, stroke 16, cap 100 ----------
SW = 16


def wordmark(x0, top, cap=100, beam=False, a_bar=True):
    """Return (svg body, width). Letters as stroked paths (outlined in the final kit)."""
    b = top + cap
    t = top + SW / 2  # centreline of top strokes
    parts = []
    x = x0
    gap = 22

    def A(x):
        w = 84
        apex_y = top + 6  # miter apex overshoots the cap line slightly
        d = f"M{f(x)} {f(b)} L{f(x + w / 2)} {f(apex_y)} L{f(x + w)} {f(b)}"
        if a_bar:
            yb = top + cap * 0.66
            k = (yb - apex_y) / (b - apex_y)
            d += f" M{f(x + w / 2 - k * w / 2)} {f(yb)} H{f(x + w / 2 + k * w / 2)}"
        return d, w

    def T(x):
        w = 76
        if beam:
            w = 34
            return f"M{f(x + w / 2)} {f(t - 30)} V{f(b)}", w
        return f"M{f(x)} {f(t)} H{f(x + w)} M{f(x + w / 2)} {f(t)} V{f(b)}", w

    def L(x):
        w = 58
        return f"M{f(x + SW / 2)} {f(top)} V{f(b - SW / 2)} H{f(x + w)}", w

    def S(x):
        w = 64
        r = (cap - SW) / 4
        cx = x + w / 2
        c1 = top + SW / 2 + r
        c2 = c1 + 2 * r
        p0 = pt(cx, c1, r, -35)
        p2 = pt(cx, c2, r, 145)
        d = (f"M{f(p0[0])} {f(p0[1])} A{f(r)} {f(r)} 0 1 0 {f(cx)} {f(c1 + r)} "
             f"A{f(r)} {f(r)} 0 1 1 {f(p2[0])} {f(p2[1])}")
        return d, w

    for fn in (A, T, L, A, S):
        d, w = fn(x)
        parts.append(d)
        x += w + gap
    width = x - gap - x0
    body = (f'<path fill="none" stroke="#000" stroke-width="{SW}" stroke-linejoin="miter" '
            f'stroke-miterlimit="10" d="{" ".join(parts)}"/>')
    if beam:
        by = top - 30
        body += f'\n<rect x="{f(x0)}" y="{f(by - SW / 2)}" width="{f(width)}" height="{SW}"/>'
    return body, width


# ---------- Concept A: Bearer — globe carried in a cradle of raised arms ----------
def ring_segment(cx, cy, r_out, r_in, a0, a1):
    """Thick arc from a0 to a1 (deg, clockwise, SVG coords) with round caps."""
    rm = (r_out + r_in) / 2
    rc = (r_out - r_in) / 2
    span = (a1 - a0) % 360
    large = 1 if span > 180 else 0
    o0, o1 = pt(cx, cy, r_out, a0), pt(cx, cy, r_out, a1)
    i0, i1 = pt(cx, cy, r_in, a0), pt(cx, cy, r_in, a1)
    return (f"M{f(o0[0])} {f(o0[1])} A{f(r_out)} {f(r_out)} 0 {large} 1 {f(o1[0])} {f(o1[1])} "
            f"A{f(rc)} {f(rc)} 0 0 1 {f(i1[0])} {f(i1[1])} "
            f"A{f(r_in)} {f(r_in)} 0 {large} 0 {f(i0[0])} {f(i0[1])} "
            f"A{f(rc)} {f(rc)} 0 0 1 {f(o0[0])} {f(o0[1])} Z")


def concept_a():
    cx, cy = 128, 104
    globe = f'<circle cx="{cx}" cy="{cy - 4}" r="50"/>'
    cradle = f'<path d="{ring_segment(cx, cy, 104, 78, 345, 195)}"/>'
    sym = globe + "\n" + cradle
    svg("a-symbol.svg", "ATLAS — Bearer", 256, sym)
    wm, w = wordmark(0, 78)
    off = 300
    svg("a-lockup.svg", "ATLAS — Bearer lockup", off + w + 16,
        sym + f'\n<g transform="translate({off} 0)">{wm}</g>')


# ---------- Concept B: Meridian A — an A drawn from a globe's meridians + equator ----------
def concept_b():
    sw = 26
    xl, xr, base = 52, 204, 222
    R = xr - xl
    apex = ((xl + xr) / 2, base - R * math.sin(math.radians(60)))
    eq = base - 64
    # x of each arc at the equator height
    dy = base - eq
    dx = R - math.sqrt(R * R - dy * dy)
    d = (f"M{f(xl)} {f(base)} A{f(R)} {f(R)} 0 0 1 {f(apex[0])} {f(apex[1])} "
         f"A{f(R)} {f(R)} 0 0 1 {f(xr)} {f(base)}")
    sym = (f'<path fill="none" stroke="#000" stroke-width="{sw}" stroke-linejoin="miter" '
           f'stroke-miterlimit="10" d="{d}"/>\n'
           f'<rect x="16" y="{f(eq - sw / 2)}" width="224" height="{sw}"/>')
    sym = f'<g transform="translate(0 -10)">{sym}</g>'
    svg("b-symbol.svg", "ATLAS — Meridian A", 256, sym)
    wm, w = wordmark(0, 78)
    off = 300
    svg("b-lockup.svg", "ATLAS — Meridian A lockup", off + w + 16,
        sym + f'\n<g transform="translate({off} 0)">{wm}</g>')


# ---------- Concept C: Pillar — the T holds up one beam over the whole name ----------
def concept_c():
    sw = 30
    # symbol: a beam carried on the apex of a bar-less A
    sym = (f'<rect x="24" y="44" width="208" height="{sw}"/>\n'
           f'<path fill="none" stroke="#000" stroke-width="{sw}" stroke-linejoin="miter" '
           f'stroke-miterlimit="10" d="M42.55 222 L128 {44 + sw} L213.45 222"/>')
    svg("c-symbol.svg", "ATLAS — Pillar", 256, sym)
    wm, w = wordmark(0, 108, a_bar=True, beam=True)
    svg("c-lockup.svg", "ATLAS — Pillar wordmark", w + 32,
        f'<g transform="translate(16 0)">{wm}</g>')


concept_a()
concept_b()
concept_c()
print("written to", OUT)
