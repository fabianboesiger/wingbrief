"""Fronten (Einheit: Region). SHV-Plakat, Zeile Planung."""
from __future__ import annotations

import math
from datetime import timedelta

import numpy as np

from .base import ALARM, GUENSTIG, KEINE, NEUTRAL, Ctx, Result, fmt


def _rid(ctx: Ctx) -> str:
    return ctx.id


def F2(ctx: Ctx) -> Result:
    r = Result("F2")
    rid = _rid(ctx)
    west = ctx.b.area_cover[f"west.{rid}"]
    reg = ctx.b.area_cover[f"reg.{rid}"]
    rate = ctx.th("F2", "west_cover")
    for i, t in enumerate(ctx.t_sfc):
        if math.isnan(west[i]) or math.isnan(reg[i]):
            r.add(t, KEINE)
            continue
        j = ctx.sfc_index(t + timedelta(hours=3))
        approaching = reg[i] >= rate or (j is not None and not math.isnan(reg[j]) and reg[j] > reg[i] + 0.02)
        st = ALARM if west[i] >= rate and approaching else NEUTRAL
        r.add(t, st, f"West {west[i]:.0%}, Region {reg[i]:.0%}")
    r.line("Fläche mit Niederschlag westlich", "%", ctx.t_sfc, west * 100)
    r.line("Fläche mit Niederschlag in der Region", "%", ctx.t_sfc, reg * 100)
    r.threshold("Schwelle Westsektor", rate * 100, "%")
    # Ensemble Tag 3–5
    ens_w = ctx.b.ens_cover.get(f"west.{rid}")
    ens_r = ctx.b.ens_cover.get(f"reg.{rid}")
    if ens_w is not None and len(ctx.t_ens):
        frac = []
        for k, t in enumerate(ctx.t_ens):
            nxt = min(k + 1, ens_r.shape[1] - 1)
            approaching = (ens_r[:, k] >= rate) | (ens_r[:, nxt] > ens_r[:, k] + 0.02)
            alarm = (ens_w[:, k] >= rate) & approaching
            fa = float(np.mean(alarm))
            frac.append(fa * 100)
            r.add(t, ALARM if fa >= 0.3 else NEUTRAL, f"{fa:.0%} der Members mit Niederschlag im Westen", ens=(fa, 1 - fa))
        r.line("Members mit organisiertem Niederschlag", "%", ctx.t_ens, frac, role="ensemble")
    la, lo = ctx.units["regions"][rid]["points"]["tal"]
    r.points.append({"name": "Region (30 km um die Regionspunkte)", "lat": la, "lon": lo, "value": ""})
    r.note = "Sektor 225–315°, 0–200 km ab Regionsmitte; Niederschlag ≥ 0.5 mm/h."
    return r


def F3(ctx: Ctx) -> Result:
    r = Result("F3")
    pt = f"{ctx.id}.voralpen"
    tal = f"{ctx.id}.tal"
    p = ctx.pmsl_hpa(tal)
    west = ctx.b.area_cover[f"west.{ctx.id}"]
    lim = ctx.th("F3", "wind_kmh")
    trough_lim = ctx.th("F3", "trough_hpa")
    sp_s, dir_s = [], []
    for i, t in enumerate(ctx.t_ml):
        sp, d = ctx.wind_at(pt, i, 3000)
        sp_s.append(sp)
        dir_s.append(d)
        k = ctx.sfc_near(t)
        if math.isnan(sp) or k is None:
            r.add(t, KEINE)
            continue
        lo, hi = max(0, k - 12), min(len(p), k + 13)
        win = p[lo:hi]
        kmin = lo + int(np.nanargmin(win))
        rise = float(np.nanmax(p[kmin:min(len(p), kmin + 13)]) - p[kmin])  # Anstieg in 12 h nach dem Minimum
        trough = 0 < kmin - lo < len(win) - 1 and rise >= trough_lim
        westerly = 225 <= d <= 315 and sp >= lim
        st = ALARM if westerly and (trough or west[k] >= 0.2) else NEUTRAL
        txt = f"3000 m: {fmt(sp, 'km/h', 0)} aus {d:.0f}°"
        if trough:
            txt += f"; Front: Druck +{rise:.1f} hPa in 12 h nach dem Minimum"
        elif west[k] >= 0.2:
            txt += f"; Niederschlag im Westen {west[k]:.0%}"
        r.add(t, st, txt)
    r.line("Wind 3000 m ü. M.", "km/h", ctx.t_ml, sp_s)
    r.line("Windrichtung 3000 m ü. M.", "°", ctx.t_ml, dir_s, axis="dir")
    r.line("Bodendruck (QFF)", "hPa", ctx.t_sfc, p, axis="right")
    r.threshold("Westwind ab", lim, "km/h")
    r.points.append(ctx.point_info(pt))
    r.note = (f"Trog = Druckminimum innerhalb ±12 h, nach dem der Druck in 12 h um mindestens {trough_lim:.0f} hPa steigt "
              "(der normale Tagesgang des Luftdrucks macht rund 1 hPa).")
    return r


def F5(ctx: Ctx) -> Result:
    r = Result("F5")
    pts = ctx.region_points()
    lpi = np.nanmax(np.stack([ctx.sfc("LPI_MAX", p) for p in pts]), axis=0)
    cov = ctx.b.area_cover[f"reg.{ctx.id}"]
    mx = ctx.b.area_max[f"reg.{ctx.id}"]
    for i, t in enumerate(ctx.t_sfc):
        if math.isnan(lpi[i]):
            r.add(t, KEINE)
            continue
        spotty = mx[i] >= 5 and cov[i] < 0.3
        st = ALARM if lpi[i] > 0 or spotty else NEUTRAL
        r.add(t, st, f"LPI {fmt(lpi[i], '', 1)}" + (", fleckig" if spotty else ""))
    r.line("Blitzpotential LPI (max. Regionspunkte)", "J/kg", ctx.t_sfc, lpi)
    r.threshold("Alarm ab", 0, "J/kg")
    r.points.extend(ctx.point_info(p) for p in pts)
    return r


def F6(ctx: Ctx) -> Result:
    r = Result("F6")
    pt = f"{ctx.id}.tal"
    lim = ctx.th("F6", "drop_k")
    zs = float(ctx.b.hsurf[ctx.b.col(pt)])
    level = max(1500.0, round(zs + 300.0, -2))
    temps = [ctx.t_at(pt, i, level) for i in range(len(ctx.t_ml))]
    for i, t in enumerate(ctx.t_ml):
        j = ctx.ml_back(t, 24)
        if j is None or math.isnan(temps[i]) or math.isnan(temps[j]):
            r.add(t, KEINE, "kein Wert 24 h vorher")
            continue
        d = temps[i] - temps[j]
        r.add(t, ALARM if d <= -lim else NEUTRAL, f"{d:+.1f} K in 24 h ({temps[i]:.1f} °C)")
    r.line(f"Temperatur {level:.0f} m ü. M.", "°C", ctx.t_ml, temps)
    r.points.append(ctx.point_info(pt))
    r.note = (f"Temperatur auf {level:.0f} m ü. M. (1500 m, mindestens 300 m über dem Gelände des Talpunkts). "
              "Vergleich mit dem Wert 24 h früher im selben Lauf (ab Tag 2).")
    return r


DRY_COVER = 0.05  # Regionsfläche mit Niederschlag unter 5 % = trocken


def _swing(p: np.ndarray, times: list, k: int, hours: float = 12) -> float:
    """Grösster minus kleinster Druck im Fenster ±hours um den Zeitschritt k."""
    vals = [p[j] for j, t in enumerate(times)
            if abs((t - times[k]).total_seconds()) <= hours * 3600 and not math.isnan(p[j])]
    return max(vals) - min(vals) if len(vals) > 1 else float("nan")


def FG(ctx: Ctx) -> Result:
    """SHV: «ausgeprägte Hochdrucklage», «stabile Wetterlage», «wenig Wind»."""
    r = Result("FG")
    tal = f"{ctx.id}.tal"
    p = ctx.pmsl_hpa(tal)
    qff, wl, stab = ctx.th("FG", "qff_hpa"), ctx.th("FG", "wind_kmh"), ctx.th("FG", "stable_hpa")
    cov = ctx.b.area_cover.get(f"reg.{ctx.id}")
    swing = np.array([_swing(p, ctx.t_sfc, k) for k in range(len(ctx.t_sfc))])
    pts = ctx.region_points()
    for i, t in enumerate(ctx.t_ml):
        k = ctx.sfc_near(t)
        if k is None or math.isnan(p[k]):
            r.add(t, KEINE)
            continue
        w10 = max(np.hypot(ctx.sfc("U_10M", q)[k], ctx.sfc("V_10M", q)[k]) * 3.6 for q in pts)
        w2k = np.nanmax([ctx.wind_at(q, i, 2000)[0] for q in pts])
        wet = cov is not None and not math.isnan(cov[k]) and cov[k] >= DRY_COVER
        high = p[k] >= qff
        stable = not math.isnan(swing[k]) and swing[k] < stab and not wet
        calm = w10 < wl and w2k < wl
        txt = (f"QFF {p[k]:.0f} hPa, Druckänderung {fmt(swing[k], 'hPa')} in 24 h, "
               f"Wind {max(w10, w2k):.0f} km/h" + (", Niederschlag" if wet else ""))
        r.add(t, GUENSTIG if high and stable and calm else NEUTRAL, txt)
    r.line("Bodendruck (QFF)", "hPa", ctx.t_sfc, p)
    r.line("Druckänderung in 24 h", "hPa", ctx.t_sfc, swing, axis="right")
    r.threshold("Hochdruck ab", qff, "hPa")
    if ctx.b.ens_pmsl:
        ct = ctx.b.col(tal)
        idx = [ctx.b.steps["ens"].index(h) for h in ctx.b.steps["ens_valid"]]
        for k, t in enumerate(ctx.t_ens):
            fo = float(np.mean([arr[idx[k], ct] / 100 >= qff for arr in ctx.b.ens_pmsl.values()]))
            r.add(t, GUENSTIG if fo >= 0.8 else NEUTRAL, f"{fo:.0%} der Members Hochdrucklage", ens=(0.0, fo))
    r.points.append(ctx.point_info(tal))
    r.note = ("Hochdrucklage = QFF im Tal der Region; stabile Wetterlage = Druck schwankt in 24 h (±12 h) weniger als "
              f"{stab:.0f} hPa und kein Niederschlag in der Region; wenig Wind = 10 m und 2000 m ü. M. an den Regionspunkten. "
              "Ensemble: nur Hochdrucklage.")
    return r


CHECKS = {"F2": F2, "F3": F3, "F5": F5, "F6": F6, "FG": FG}
