"""Regiowind (Einheit: Tal). SHV-Plakat, Zeile Planung."""
from __future__ import annotations

import math
from datetime import timedelta

import numpy as np

from .. import vertical
from ..extract import TZ, section_of
from .base import ALARM, GUENSTIG, JA, KEINE, NEIN, NEUTRAL, Ctx, Result, bearing, fmt, hpa1, in_dir

SUMMER = range(4, 11)
THERMAL_HOURS = range(10, 19)  # 10–19 Uhr Ortszeit


def _thermal(t) -> tuple[bool, str]:
    """Ist thermischer Talwind möglich (April–Oktober, tagsüber)? Zweiter Wert: Grund, falls nicht."""
    lt = t.astimezone(TZ)
    if lt.month not in SUMMER:
        return False, "Winterhalbjahr"
    if lt.hour not in THERMAL_HOURS:
        return False, "nicht tagsüber"
    return True, ""


def _precip_48h(ctx: Ctx, i: int) -> tuple[float, float]:
    """Niederschlag der letzten (bis zu) 48 h an den Talpunkten, Mittel in mm; zweiter Wert: Stunden."""
    t = ctx.t_sfc[i]
    j = ctx.sfc_back(t, 48)
    hours = 48.0
    if j is None:
        j, hours = 0, (t - ctx.t_sfc[0]).total_seconds() / 3600
    pts = ctx.valley_points()
    vals = [ctx.sfc("TOT_PREC", p)[i] - ctx.sfc("TOT_PREC", p)[j] for p in pts]
    return float(np.nanmean(vals)), hours


def _snow(ctx: Ctx, i: int) -> float:
    return float(np.nanmean([ctx.sfc("SNOWC", p)[i] for p in ctx.valley_points()]))


def R2(ctx: Ctx) -> Result:
    r = Result("R2")
    for t in ctx.rep_times():
        lt = t.astimezone(TZ)
        yes = lt.month in SUMMER and section_of(t) == "nachmittag"
        r.add(t, JA if yes else NEIN, f"{lt:%B}, {'Nachmittag' if section_of(t) == 'nachmittag' else 'nicht Nachmittag'}")
    return r


def R3(ctx: Ctx) -> Result:
    r = Result("R3")
    v = ctx.unit
    feats = [x for x, on in (("langes, grosses Tal", v.get("long_valley")), ("Talverengung", v.get("narrows"))) if on]
    for t in ctx.rep_times():
        r.add(t, JA if feats else NEIN, ", ".join(feats) or "kein langes Tal, keine Talverengung")
    r.points.extend(ctx.point_info(p) for p in ctx.valley_points())
    return r


def R4(ctx: Ctx) -> Result:
    r = Result("R4")
    text = ctx.unit.get("pumping")
    ns = hpa1(ctx.pmsl_hpa(ctx.station("south")) - ctx.pmsl_hpa(ctx.station("north")))
    for i, t in enumerate(ctx.t_sfc):
        if not text:
            r.add(t, NEIN, "keine besonderen Hinweise auf der Karte für dieses Tal")
            continue
        extra = f" Südüberdruck {ns[i]:.1f} hPa: Pässe werden möglicherweise nicht mehr überspült." if ns[i] > 1 else ""
        r.add(t, JA, text + extra)
    r.line("Lugano − Zürich", "hPa", ctx.t_sfc, ns)
    r.note = text or ""
    return r


def R5(ctx: Ctx) -> Result:
    r = Result("R5")
    s_lim, p_lim = ctx.th("R5", "snow"), ctx.th("R5", "precip_mm")
    snow, prec = [], []
    for i, t in enumerate(ctx.t_sfc):
        s = _snow(ctx, i)
        p, hours = _precip_48h(ctx, i)
        snow.append(s)
        prec.append(p)
        if math.isnan(s):
            r.add(t, KEINE)
            continue
        yes = s < s_lim and p < p_lim
        r.add(t, JA if yes else NEIN, f"Schnee {s:.0f} %, Niederschlag {p:.1f} mm/{hours:.0f} h")
    r.line("Schneebedeckung Talpunkte", "%", ctx.t_sfc, snow)
    r.line("Niederschlag letzte 48 h", "mm", ctx.t_sfc, prec, axis="right")
    r.note = "In den ersten 48 h des Laufs zählt nur der Niederschlag seit Laufbeginn."
    return r


def upvalley_from(ctx: Ctx) -> float:
    """Richtung (woher), aus der ein talaufwärts wehender Wind kommt."""
    axis = ctx.unit["axis"]
    return bearing(tuple(axis[-1]), tuple(axis[0]))


def _is_upvalley(ctx: Ctx, direction: float) -> bool:
    b = upvalley_from(ctx)
    return in_dir(direction, b - 60, b + 60)


def _lf_dir(ctx: Ctx) -> dict:
    ts, vs = ctx.lf(ctx.unit["station"], "dkl010h0")
    return dict(zip(ts, vs))


def _lf_day(ctx: Ctx, param: str, day) -> list[tuple]:
    ts, vs = ctx.lf(ctx.unit["station"], param)
    return [(t, v) for t, v in zip(ts, vs) if t.astimezone(TZ).date() == day]


def R6(ctx: Ctx) -> Result:
    r = Result("R6")
    abbr = ctx.unit["station"]
    for t in ctx.rep_times():
        if t.astimezone(TZ).month not in SUMMER:
            r.add(t, NEUTRAL, "Winterhalbjahr: kein thermischer Talwind")
            continue
        prev = t.astimezone(TZ).date() - timedelta(days=1)
        rows = [(tt, v) for tt, v in _lf_day(ctx, "fu3010h0", prev) if 12 <= tt.astimezone(TZ).hour <= 18]
        if not rows:
            r.add(t, KEINE, "keine Lokalprognose für den Vortag")
            continue
        dirs = _lf_dir(ctx)
        exceed = []
        for tt, v in rows:
            c = ctx.clim_wind(abbr, tt)
            if c and _is_upvalley(ctx, float(dirs.get(tt, float("nan")))):
                exceed.append((v - c[3], v, c[3]))
        if not exceed and rows:
            r.add(t, NEUTRAL, "Vortag kein talaufwärts wehender Wind über P75")
            continue
        if not exceed:
            r.add(t, KEINE, "keine Klimatologie")
            continue
        mn = ctx.th("R6", "min_kmh")
        d, v, p75 = max(exceed, key=lambda x: x[1])
        hit = any(dd >= 0 and vv >= mn for dd, vv, _ in exceed)
        r.add(t, ALARM if hit else NEUTRAL, f"Vortag max. {v:.0f} km/h talaufwärts (P75 {p75:.0f})")
    ts, vs = ctx.lf(abbr, "fu3010h0")
    r.line(f"Lokalprognose Mittelwind {abbr}", "km/h", ts, vs)
    r.line("Klima P75", "km/h", ts, [(ctx.clim_wind(abbr, t) or [None] * 5)[3] for t in ts], role="klima")
    r.note = (f"Referenzstation {abbr}. Vortag = Prognose für den Tag davor (für heute: Lauf von gestern). "
              "Nur April–Oktober (thermischer Talwind).")
    return r


def R7(ctx: Ctx) -> Result:
    r = Result("R7")
    pt = f"{ctx.id}.0"
    side = ctx.unit["side"]
    lim = ctx.th("R7", "wind_kmh")
    sp_s = []
    for i, t in enumerate(ctx.t_ml):
        sp, d = ctx.wind_at(pt, i, 800, agl=True)
        sp_s.append(sp)
        if side == "inneralpin":
            r.add(t, NEUTRAL, "inneralpines Tal: nicht anwendbar")
            continue
        if math.isnan(sp):
            r.add(t, KEINE)
            continue
        if t.astimezone(TZ).month not in SUMMER:
            r.add(t, NEUTRAL, f"{sp:.0f} km/h aus {d:.0f}° (Winterhalbjahr: kein thermischer Talwind)")
            continue
        sector = (315, 45) if side == "nord" else (90, 180)
        yes = in_dir(d, *sector) and sp >= lim
        r.add(t, ALARM if yes else NEUTRAL, f"{sp:.0f} km/h aus {d:.0f}°")
    r.line("Wind 800 m über Grund (Talmündung)", "km/h", ctx.t_ml, sp_s)
    r.threshold("ab", lim, "km/h")
    r.points.append(ctx.point_info(pt))
    return r


DRY_COVER = 0.05


def _wet_day(ctx: Ctx, day) -> bool | None:
    """Hat die Region tagsüber (10–18 Uhr) Niederschlag auf ≥ 5 % der Fläche? None = keine Daten."""
    cov = ctx.b.area_cover.get(f"reg.{ctx.region_id()}")
    if cov is None:
        return None
    vals = [cov[i] for i, t in enumerate(ctx.t_sfc)
            if t.astimezone(TZ).date() == day and 10 <= t.astimezone(TZ).hour <= 18 and not math.isnan(cov[i])]
    if not vals:
        return None
    return max(vals) >= DRY_COVER


def R8(ctx: Ctx) -> Result:
    r = Result("R8")
    abbr = ctx.unit["station"]
    for t in ctx.rep_times():
        day = t.astimezone(TZ).date()
        rows = _lf_day(ctx, "tre200h0", day)
        c = ctx.clim_tamp(abbr, day.month)
        if len(rows) < 20 or not c:
            r.add(t, KEINE, "Tag nicht vollständig in der Lokalprognose")
            continue
        vals = [v for _, v in rows]
        amp = max(vals) - min(vals)
        if day.month not in SUMMER:
            r.add(t, NEUTRAL, f"Amplitude {amp:.1f} K (Winterhalbjahr)")
            continue
        txt = f"Amplitude {amp:.1f} K (P25 {c[0]:.1f})"
        hit = amp < c[0]
        if hit:
            wet = _wet_day(ctx, day)
            if wet is None or wet:
                hit = False
                txt += ", aber Niederschlag: geringe Erwärmung durch Wolken/Regen, kein Hinweis auf Kaltluft" if wet \
                    else ", Niederschlag unbekannt"
        r.add(t, ALARM if hit else NEUTRAL, txt)
    ts, vs = ctx.lf(abbr, "tre200h0")
    r.line(f"Lokalprognose Temperatur {abbr}", "°C", ts, vs)
    r.note = (f"Referenzstation {abbr}; Klimatologie der Tagesamplitude im selben Monat. Zählt nur an trockenen Tagen: "
              "Bei Wolken oder Regen ist die Erwärmung auch ohne einfliessende Kaltluft gering.")
    return r


def R9(ctx: Ctx) -> Result:
    r = Result("R9")
    abbr = ctx.unit["station"]
    mn = ctx.th("R9", "min_kmh")
    ts, vs = ctx.lf(abbr, "fu3010h0")
    dirs = _lf_dir(ctx)
    p75 = []
    for t, v in zip(ts, vs):
        c = ctx.clim_wind(abbr, t)
        p75.append(c[3] if c else None)
        d = float(dirs.get(t, float("nan")))
        if c is None:
            r.add(t, KEINE)
            continue
        up = _is_upvalley(ctx, d)
        txt = f"{v:.0f} km/h aus {d:.0f}° (P75 {c[3]:.0f})" + ("" if up else ", nicht talaufwärts")
        hit = up and v >= c[3] and v >= mn
        thermal, why = _thermal(t)
        if hit and not thermal:
            hit = False
            txt += f", kein thermischer Talwind ({why}; starker Wind → U3)"
        r.add(t, ALARM if hit else NEUTRAL, txt)
    r.line(f"Lokalprognose Mittelwind {abbr}", "km/h", ts, vs)
    r.line("Klima P75", "km/h", ts, p75, role="klima")
    r.threshold("mindestens", mn, "km/h")
    r.note = (f"Referenzstation {abbr} (statistisch verbesserte Lokalprognose MeteoSchweiz). "
              f"Talwind = talaufwärts, aus {upvalley_from(ctx):.0f}° ±60°. Zählt nur April–Oktober, 10–19 Uhr "
              "(thermischer Talwind); starker Wind sonst prüft U3.")
    return r


def R10(ctx: Ctx) -> Result:
    r = Result("R10")
    n = len(ctx.unit["axis"])
    pt = f"{ctx.id}.{n // 2}"
    crest = float(ctx.unit["crest_m"])
    lim = ctx.th("R10", "inversion_k")
    bases = []
    for i, t in enumerate(ctx.t_ml):
        p = ctx.profile(pt, i)
        inv = [x for x in vertical.inversions(p["z"], p["T"], p["zs"] + 200, top=crest, min_strength=lim)
               if x["base"] < crest]
        bases.append(inv[0]["base"] if inv else float("nan"))
        if not inv:
            r.add(t, NEUTRAL, "keine Inversion unter Kretenhöhe")
            continue
        txt = f"Inversion {inv[0]['strength']:.1f} K ab {inv[0]['base']:.0f} m"
        thermal, why = _thermal(t)
        if thermal and section_of(t) not in ("mittag", "nachmittag"):
            thermal, why = False, "nicht Mittag/Nachmittag"
        if not thermal:
            r.add(t, NEUTRAL, f"{txt}, aber kein thermischer Talwind ({why})")
            continue
        r.add(t, ALARM, txt)
    r.line("Inversionsbasis unter Kretenhöhe", "m ü. M.", ctx.t_ml, bases)
    r.threshold("Kretenhöhe", crest, "m ü. M.")
    r.points.append(ctx.point_info(pt))
    r.note = ("Die Inversion presst den Talwind unter die Kreten (Venturieffekt). Zählt deshalb nur, wenn thermischer "
              "Talwind möglich ist: April–Oktober, Mittag und Nachmittag. Kaltluftseen im Winter lösen nicht aus.")
    return r


DULL_HOURS = range(10, 16)  # Sonneneinstrahlung: 10–16 Uhr Ortszeit


def RG(ctx: Ctx) -> Result:
    """SHV: November bis März, wenig Sonneneinstrahlung; schneebedeckte Oberfläche, nasse Böden."""
    r = Result("RG")
    s_lim, p_lim, c_lim = ctx.th("RG", "snow"), ctx.th("RG", "precip_mm"), ctx.th("RG", "clct")
    clct = ctx.clct(ctx.valley_points())
    by_day: dict = {}
    for i, t in enumerate(ctx.t_sfc):
        lt = t.astimezone(TZ)
        if lt.hour in DULL_HOURS and not math.isnan(clct[i]):
            by_day.setdefault(lt.date(), []).append(clct[i])
    day_clct = {d: float(np.mean(v)) for d, v in by_day.items()}
    for i, t in enumerate(ctx.t_sfc):
        lt = t.astimezone(TZ)
        s = _snow(ctx, i)
        p, hours = _precip_48h(ctx, i)
        c = day_clct.get(lt.date(), float("nan"))
        reasons = [txt for txt, on in (
            ("Nov.–März", lt.month in (11, 12, 1, 2, 3)),
            (f"wenig Sonne (Bewölkung {c:.0f} %)", not math.isnan(c) and c >= c_lim),
            (f"Schnee {s:.0f} %", not math.isnan(s) and s >= s_lim),
            (f"Niederschlag {p:.0f} mm", p >= p_lim),
        ) if on]
        if reasons:
            r.add(t, GUENSTIG, ", ".join(reasons))
        else:
            r.add(t, NEUTRAL, f"Bewölkung {fmt(c, '%', 0)}, Schnee {fmt(s, '%', 0)}, Niederschlag {p:.1f} mm")
    r.line("Gesamtbewölkung Talpunkte", "%", ctx.t_sfc, clct)
    r.note = "Wenig Sonneneinstrahlung = mittlere Gesamtbewölkung der Talpunkte zwischen 10 und 16 Uhr des Tages."
    return r


CHECKS = {"R2": R2, "R3": R3, "R4": R4, "R5": R5, "R6": R6, "R7": R7, "R8": R8, "R9": R9, "R10": R10, "RG": RG}
