"""Wärmegewitter / Luftschichtung (Einheit: Region). SHV-Plakat, Zeile Planung."""
from __future__ import annotations

import math

import numpy as np

from .. import vertical
from ..extract import TZ
from .base import ALARM, GUENSTIG, KEINE, NEUTRAL, Ctx, Result, fmt, hpa1

STORM_SEASON = range(4, 10)  # April–September
DRY_COVER = 0.05  # Regionsfläche mit Niederschlag unter 5 % = trocken (wie WG)


def W2(ctx: Ctx) -> Result:
    r = Result("W2")
    tal = f"{ctx.id}.tal"
    p = ctx.pmsl_hpa(tal)
    st = {k: ctx.pmsl_hpa(ctx.station(k)) for k in ("west", "east", "south", "north")}
    qff, grad = ctx.th("W2", "qff_hpa"), ctx.th("W2", "grad_hpa")
    allp = np.stack(list(st.values()) + [p])
    spread = hpa1(np.nanmax(allp, axis=0) - np.nanmin(allp, axis=0))
    wl = ctx.th("W2", "wind_kmh")
    for i, t in enumerate(ctx.t_ml):
        k = ctx.sfc_near(t)
        if k is None or math.isnan(p[k]):
            r.add(t, KEINE)
            continue
        w = ctx.wind_at(f"{ctx.id}.voralpen", i, 3000)[0]
        flat = p[k] < qff and spread[k] < grad and not math.isnan(w) and w < wl
        txt = f"QFF {p[k]:.1f} hPa, Spannweite {spread[k]:.1f} hPa, Wind 3000 m {fmt(w, 'km/h', 0)}"
        if flat and t.astimezone(TZ).month not in STORM_SEASON:
            flat = False
            txt += " (ausserhalb der Wärmegewitter-Saison April–September)"
        r.add(t, ALARM if flat else NEUTRAL, txt)
    r.line("Bodendruck (QFF) Region", "hPa", ctx.t_sfc, p)
    r.line("Druck-Spannweite über die Schweiz", "hPa", ctx.t_sfc, spread, axis="right")
    r.threshold("Tiefdruck unter", qff, "hPa")
    r.points.append(ctx.point_info(tal))
    r.note = ("Spannweite = grösster minus kleinster QFF von Genf, Kloten, Lugano, Zürich und der Region. "
              "Zusätzlich schwacher Wind auf 3000 m ü. M. (flache Lage = schwache Strömung). "
              "Zählt nur April–September (Wärmegewitter-Saison).")
    return r


def W3(ctx: Ctx) -> Result:
    r = Result("W3")
    cov = ctx.b.area_cover[f"reg.{ctx.id}"]
    mx = ctx.b.area_max[f"reg.{ctx.id}"]
    lim_max, lim_cov = ctx.th("W3", "max_mm_h"), ctx.th("W3", "cover")
    for i, t in enumerate(ctx.t_sfc):
        if math.isnan(mx[i]):
            r.add(t, KEINE)
            continue
        st = ALARM if mx[i] >= lim_max and cov[i] < lim_cov else NEUTRAL
        r.add(t, st, f"max {mx[i]:.1f} mm/h, Fläche {cov[i]:.0%}")
    r.line("Maximale Niederschlagsrate", "mm/h", ctx.t_sfc, mx)
    r.line("Fläche mit Niederschlag", "%", ctx.t_sfc, cov * 100, axis="right")
    r.threshold("Intensität ab", lim_max, "mm/h")
    r.points.extend(ctx.point_info(p) for p in ctx.region_points())
    return r


def W4(ctx: Ctx) -> Result:
    r = Result("W4")
    pts = ctx.region_points()
    cape = np.nanmax(np.stack([ctx.sfc("CAPE_ML", p) for p in pts]), axis=0)
    lim = ctx.th("W4", "cape")
    for i, t in enumerate(ctx.t_sfc):
        if math.isnan(cape[i]):
            r.add(t, KEINE)
            continue
        afternoon = 12 <= t.astimezone(TZ).hour <= 18
        r.add(t, ALARM if cape[i] >= lim and afternoon else NEUTRAL, f"CAPE {cape[i]:.0f} J/kg")
    r.line("CAPE (mittlere Schicht), max. Regionspunkte", "J/kg", ctx.t_sfc, cape)
    r.threshold("Hinweis ab", lim, "J/kg")
    r.points.extend(ctx.point_info(p) for p in pts)
    return r


def _theta_e_850(ctx: Ctx, point: str, i: int) -> float:
    p = ctx.profile(point, i)
    if p["P"].max() < 85000:
        return float("nan")
    t = vertical.at_pressure(p["P"], p["T"], 85000)
    q = vertical.at_pressure(p["P"], p["QV"], 85000)
    if math.isnan(t) or math.isnan(q):
        return float("nan")
    return vertical.theta_e(t, q, 85000) - 273.15


def W5(ctx: Ctx) -> Result:
    r = Result("W5")
    pts = ctx.region_points()
    lim = ctx.th("W5", "theta_e_c")
    vals = []
    for i, t in enumerate(ctx.t_ml):
        cand = [v for v in (_theta_e_850(ctx, p, i) for p in pts) if not math.isnan(v)]
        v = max(cand) if cand else float("nan")
        vals.append(v)
        if math.isnan(v):
            r.add(t, KEINE, "850 hPa liegt hier überall unter dem Gelände")
            continue
        r.add(t, ALARM if v > lim else NEUTRAL, fmt(v, "°C"))
    r.line("Theta-E 850 hPa", "°C", ctx.t_ml, vals)
    r.threshold("SHV-Schwelle", lim, "°C")
    r.points.extend(ctx.point_info(p) for p in pts)
    r.note = "850 hPa (ca. 1500 m ü. M.) wird an allen Regionspunkten gerechnet, wo die Fläche über dem Gelände liegt; der höchste Wert zählt."
    return r


def flight_band(ctx: Ctx, zs: float) -> tuple[float, float]:
    """Flughöhen-Band für Inversionen: Talpunkt + 500 m (mind. Gelände + 300 m) bis Flughöhen-Grenze."""
    return max(ctx.ground_m() + 500.0, zs + 300.0), ctx.flight_top_m()


def band_inversions(ctx: Ctx, p: dict, min_k: float = 1.0) -> list[dict]:
    lo, hi = flight_band(ctx, p["zs"])
    return [x for x in vertical.inversions(p["z"], p["T"], lo, top=hi + 500, min_strength=min_k) if lo <= x["base"] <= hi]


SINK_SAME_LAYER_M = 600


def labile_under_stable(p: dict, lo: float, hi: float, labile: float) -> tuple[float, float] | None:
    """Labile 500 m-Schicht (≥ labile °C/100 m) in [lo, hi], direkt darüber (innerhalb 500 m) stabil
    (Abnahme < 0.3 °C/100 m) oder eine Inversion. Rückgabe: (Rate, Oberkante der labilen Schicht)."""
    zb = lo
    while zb + 500 <= hi + 1e-6:
        rate = vertical.lapse_rate(p["z"], p["T"], zb, zb + 500)
        if not math.isnan(rate) and rate >= labile:
            top = zb + 500
            above = vertical.lapse_rate(p["z"], p["T"], top, top + 500)
            inv = [x for x in vertical.inversions(p["z"], p["T"], top, top=top + 1000) if x["base"] <= top + 500]
            if (not math.isnan(above) and above < 0.3) or inv:
                return rate, top
        zb += 100
    return None


def W6(ctx: Ctx) -> Result:
    r = Result("W6")
    pts = ctx.region_points()
    labels = {p: p.split(".")[1] for p in pts}
    names = {"tal": "Tal", "voralpen": "Voralpen", "kamm": "Kamm"}
    lim, sink, labile = ctx.th("W6", "lapse"), ctx.th("W6", "sink_m"), ctx.th("W6", "labile")
    top = ctx.flight_top_m()
    rates, bases = [], []
    inv_hist: dict[str, list] = {p: [] for p in pts}
    for i, t in enumerate(ctx.t_ml):
        j = ctx.ml_back(t, 24)
        best = None  # (Rang, Text, Rate, Basis)
        best_rate, best_base = float("nan"), float("nan")
        for pt in pts:
            p = ctx.profile(pt, i)
            lo = max(1500.0, p["zs"] + 300.0)
            hi = min(3000.0, top)
            rate, zb = vertical.max_lapse(p["z"], p["T"], lo, hi)
            capped = labile_under_stable(p, lo, hi, labile)
            invs = band_inversions(ctx, p)
            inv_hist[pt].append(invs)
            sinking = None
            if j is not None:
                for b in invs:
                    for a in inv_hist[pt][j]:
                        drop = a["base"] - b["base"]
                        if sink <= drop <= SINK_SAME_LAYER_M + sink:
                            sinking = (a["base"], b["base"])
            too_labile = not math.isnan(rate) and rate >= lim
            head = f"{names[labels[pt]]} (Gelände {p['zs']:.0f} m)"
            if sinking:
                txt = f"{head}: Inversion sinkt von {sinking[0]:.0f} auf {sinking[1]:.0f} m"
            elif too_labile:
                txt = f"{head}: zu hohe Labilität, {rate:.2f} °C/100 m ab {zb:.0f} m"
            elif capped:
                txt = f"{head}: labile Luft ({capped[0]:.2f} °C/100 m) stösst bei {capped[1]:.0f} m an stabile Schicht"
            else:
                txt = f"{head}: {fmt(rate, '°C/100 m', 2)}" + (f"; Inversion ab {invs[0]['base']:.0f} m" if invs else "")
            rank = 2 if (sinking or too_labile or capped) else (0 if math.isnan(rate) and not invs else 1)
            if best is None or rank > best[0] or (rank == best[0] and not math.isnan(rate) and (math.isnan(best[2]) or rate > best[2])):
                best = (rank, txt, rate, invs[0]["base"] if invs else float("nan"))
            if not math.isnan(rate):
                best_rate = rate if math.isnan(best_rate) else max(best_rate, rate)
            if invs:
                best_base = invs[0]["base"] if math.isnan(best_base) else min(best_base, invs[0]["base"])
        rates.append(best_rate)
        bases.append(best_base)
        if best is None or best[0] == 0:
            r.add(t, KEINE)
            continue
        r.add(t, ALARM if best[0] == 2 else NEUTRAL, best[1])
    r.line("Grösste Temperaturabnahme 1500–3000 m", "°C/100 m", ctx.t_ml, rates)
    r.line("Basis der untersten Inversion auf Flughöhe", "m ü. M.", ctx.t_ml, bases, axis="right")
    r.threshold("SHV: zu hohe Labilität ab", lim, "°C/100 m")
    r.points.extend(ctx.point_info(p) for p in pts)
    r.note = (f"Inversionen zählen nur auf Flughöhe: ab {ctx.ground_m() + 500:.0f} m ü. M. (Talpunkt + 500 m) bis "
              f"{top:.0f} m ü. M. Kaltluftseen im Tal oder Mittelland zählen nicht. «Sinkt» = dieselbe Schicht liegt "
              f"24 h später {sink:.0f}–{SINK_SAME_LAYER_M + sink:.0f} m tiefer.")
    return r


def W8(ctx: Ctx) -> Result:
    r = Result("W8")
    tal = f"{ctx.id}.tal"
    p = ctx.pmsl_hpa(tal)
    lim = ctx.th("W8", "rise_hpa")
    rise = []
    for i, t in enumerate(ctx.t_sfc):
        j = ctx.sfc_back(t, 24)
        if j is None or math.isnan(p[i]):
            rise.append(float("nan"))
            r.add(t, KEINE, "kein Wert 24 h vorher")
            continue
        d = p[i] - p[j]
        rise.append(d)
        r.add(t, ALARM if d >= lim else NEUTRAL, f"{d:+.1f} hPa in 24 h")
    r.line("Druckänderung 24 h", "hPa", ctx.t_sfc, rise)
    r.threshold("Subsidenz ab", lim, "hPa")
    r.points.append(ctx.point_info(tal))
    return r


def _rh_at(p: dict, idx: int | None = None, z: float | None = None) -> float:
    """Relative Feuchte auf Höhe z (m ü. M.) oder an der Modellfläche idx."""
    if z is not None:
        tt, qq, pp = (vertical.at_height(p["z"], p[v], z) for v in ("T", "QV", "P"))
    else:
        tt, qq, pp = p["T"][idx], p["QV"][idx], p["P"][idx]
    return vertical.rel_humidity(tt, qq, pp) if not math.isnan(tt) else float("nan")


def WG(ctx: Ctx) -> Result:
    """SHV: trockenes, sonniges Wetter; starke Höheninversionen; sehr trockene Luft am Boden und in mittleren Höhen."""
    r = Result("WG")
    pt, tal = f"{ctx.id}.voralpen", f"{ctx.id}.tal"
    cov = ctx.b.area_cover.get(f"reg.{ctx.id}")
    clct = ctx.clct(ctx.region_points())
    inv_k, rh_lim = ctx.th("WG", "inversion_k"), ctx.th("WG", "rh")
    rh_g_lim, sun_lim = ctx.th("WG", "rh_ground"), ctx.th("WG", "clct")
    strengths, rhs, rhgs = [], [], []
    for i, t in enumerate(ctx.t_ml):
        p = ctx.profile(pt, i)
        s = max((x["strength"] for x in band_inversions(ctx, p, min_k=0.5)), default=0.0)
        rh = _rh_at(p, z=3000)
        pg = ctx.profile(tal, i)
        rhg = _rh_at(pg, idx=int(np.argmin(pg["z"])))
        strengths.append(s)
        rhs.append(rh)
        rhgs.append(rhg)
        if t.astimezone(TZ).month not in STORM_SEASON:
            r.add(t, GUENSTIG, "ausserhalb der Wärmegewitter-Saison (April–September)")
            continue
        k = ctx.sfc_near(t)
        if k is None:
            r.add(t, KEINE)
            continue
        wet = cov is not None and not math.isnan(cov[k]) and cov[k] >= DRY_COVER
        cloudy = not math.isnan(clct[k]) and clct[k] >= sun_lim
        inv = s >= inv_k
        dry_air = (not math.isnan(rh) and rh < rh_lim) and (not math.isnan(rhg) and rhg < rh_g_lim)
        ok = not wet and not cloudy and (inv or dry_air)
        txt = (f"Bewölkung {fmt(clct[k], '%', 0)}, Höheninversion {s:.1f} K, "
               f"RF Boden {fmt(rhg, '%', 0)}, RF 3000 m {fmt(rh, '%', 0)}" + (", Niederschlag" if wet else ""))
        r.add(t, GUENSTIG if ok else NEUTRAL, txt)
    r.line("Stärkste Inversion auf Flughöhe", "K", ctx.t_ml, strengths)
    r.line("Relative Feuchte 3000 m ü. M.", "%", ctx.t_ml, rhs, axis="right")
    r.line("Relative Feuchte am Boden (Tal)", "%", ctx.t_ml, rhgs, axis="right")
    r.line("Gesamtbewölkung Region", "%", ctx.t_sfc, clct, axis="right")
    r.threshold("starke Inversion ab", inv_k, "K")
    r.points.append(ctx.point_info(pt))
    r.note = ("Ausserhalb April–September (keine Wärmegewitter) erfüllt. Sonst: trocken (kein Niederschlag in der Region) "
              "und sonnig (Gesamtbewölkung der Regionspunkte), dazu eine starke Höheninversion oder sehr trockene Luft "
              "am Boden (unterste Modellfläche im Tal) und in mittleren Höhen (3000 m ü. M.). Höheninversion = Inversion "
              "auf Flughöhe (Talpunkt + 500 m bis Flughöhen-Grenze der Region), nicht ein Kaltluftsee im Tal.")
    return r


CHECKS = {"W2": W2, "W3": W3, "W4": W4, "W5": W5, "W6": W6, "W8": W8, "WG": WG}
