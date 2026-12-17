"""Tests für Profile, Geometrie, Aggregation und SHV-Ampellogik sowie synthetische Föhn-/Bise-Fälle."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from wingbrief import engine, vertical
from wingbrief.checks import base, foehn, fronten, wind
from wingbrief.checks.base import ACHTUNG, ALARM, GUENSTIG, JA, KEINE, NEIN, NEUTRAL, UNSICHER, Entry
from wingbrief.extract import ML_LEVELS, Bundle, load_units

T0 = datetime(2026, 11, 15, 6, tzinfo=timezone.utc)


# ------------------------------------------------------------- vertical
def test_at_height_and_wind():
    z = np.array([3000.0, 2000.0, 1000.0])
    v = np.array([-10.0, 0.0, 10.0])
    assert vertical.at_height(z, v, 1500) == pytest.approx(5.0)
    assert np.isnan(vertical.at_height(z, v, 500))
    sp, d = vertical.wind(0.0, -10.0)  # Wind nach Süden = aus Norden
    assert sp == pytest.approx(36.0)
    assert d == pytest.approx(0.0)
    sp, d = vertical.wind(-10.0, 0.0)  # nach Westen = aus Osten
    assert d == pytest.approx(90.0)


def test_theta_e_reasonable():
    # warm-feuchte Sommerluft: 20 °C, 12 g/kg auf 850 hPa -> deutlich über 60 °C
    te = vertical.theta_e(293.15, 0.012, 85000) - 273.15
    assert 60 < te < 80
    # kalte, trockene Luft
    assert vertical.theta_e(268.15, 0.002, 85000) - 273.15 < 25


def test_inversions_and_lapse():
    z = np.array([3000.0, 2500.0, 2000.0, 1500.0, 1000.0, 500.0])
    t = np.array([-8.0, -5.0, -1.0, 2.0, 0.0, 3.0]) + 273.15  # Inversion 1000→1500 m
    inv = vertical.inversions(z, t, 400)
    assert inv and inv[0]["base"] == 1000.0 and inv[0]["strength"] == pytest.approx(2.0)
    assert vertical.lapse_rate(z, t, 2000, 3000) == pytest.approx(0.7)


def test_direction_helpers():
    assert base.in_dir(350, 315, 45)
    assert base.in_dir(10, 315, 45)
    assert not base.in_dir(100, 315, 45)
    assert vertical.angle_diff(350, 10) == pytest.approx(20)
    assert base.bearing((46.0, 8.0), (47.0, 8.0)) == pytest.approx(0, abs=0.5)


# --------------------------------------------------------- Aggregation
def _e(status, ens=None):
    return Entry(T0, status, "", ens)


def test_aggregate_alarm_wins():
    st, _, _ = engine.aggregate([_e(NEUTRAL), _e(ALARM), _e(ACHTUNG)], "alarm", False)
    assert st == ALARM


def test_aggregate_guenstig_needs_all():
    assert engine.aggregate([_e(GUENSTIG), _e(GUENSTIG)], "guenstig", False)[0] == GUENSTIG
    assert engine.aggregate([_e(GUENSTIG), _e(NEUTRAL)], "guenstig", False)[0] == NEUTRAL


def test_aggregate_ensemble_thresholds():
    assert engine.aggregate([_e(NEUTRAL, (0.35, 0.65))], "alarm", True)[0] == ALARM
    assert engine.aggregate([_e(NEUTRAL, (0.1, 0.9))], "alarm", True)[0] == NEUTRAL
    assert engine.aggregate([_e(NEUTRAL, (0.2, 0.6))], "alarm", True)[0] == UNSICHER


def test_aggregate_faktor():
    assert engine.aggregate([_e(NEIN), _e(JA)], "faktor", False)[0] == JA
    assert engine.aggregate([], "faktor", False)[0] == KEINE


def test_phenomenon_level_shv_logic():
    cat = engine.load_catalog()
    # Föhn: O4 Alarm -> Alarm
    assert engine.phenomenon_level({"O4": ALARM, "OG": NEUTRAL}, cat, "foehn") == ALARM
    # alle günstigen Zeichen erfüllt, keine Alarmzeichen -> ok
    sts = {c: NEUTRAL for c, v in cat["checks"].items() if v["phenomenon"] == "foehn" and v["kind"] == "alarm"}
    sts["OG"] = GUENSTIG
    assert engine.phenomenon_level(sts, cat, "foehn") == "ok"
    # keine Alarmzeichen, aber günstiges Zeichen fehlt -> Achtung
    sts["OG"] = NEUTRAL
    assert engine.phenomenon_level(sts, cat, "foehn") == ACHTUNG
    # Näherung (W4) hebt nur auf Achtung
    g = {c: NEUTRAL for c, v in cat["checks"].items() if v["phenomenon"] == "gewitter"}
    g["W4"] = ALARM
    g["WG"] = GUENSTIG
    assert engine.phenomenon_level(g, cat, "gewitter") == ACHTUNG


def test_catalog_complete():
    cat = engine.load_catalog()
    implemented = set()
    for m in engine.MODULES.values():
        implemented |= set(m.CHECKS)
    for cid, c in cat["checks"].items():
        assert c["data"] in "ATL"
        assert c["kind"] in ("alarm", "guenstig", "faktor")
        if c["data"] in "AT":
            assert cid in implemented, f"{cid} ist im Katalog, aber nicht implementiert"
        else:
            assert cid in engine.PROXY or c.get("links"), f"{cid}: L-Check ohne Link"
    assert implemented <= set(cat["checks"])


# ----------------------------------------------- synthetische Bündel
def _bundle(pmsl_south=1015.0, pmsl_north=1010.0, t_north=2.0, t_south=-1.0,
            u=0.0, v=0.0, n_ml=3) -> Bundle:
    units = load_units()
    names = []
    for rid, r in units["regions"].items():
        names += [f"{rid}.{k}" for k in r["points"]]
    for vid, vv in units["valleys"].items():
        names += [f"{vid}.{i}" for i in range(len(vv["axis"]))]
    for pid in units["passes"]:
        names += [f"pass.{pid}.{k}" for k in ("crest", "north", "south")]
    names += [f"st.{a}" for a in units["pressure_stations"].values()]
    points = {n: (46.5, 8.5) for n in names}
    npts = len(names)
    steps = {"sfc": list(range(0, 13)), "ml": list(range(0, n_ml)), "ens": [], "ens_valid": []}
    b = Bundle(run=T0, today=date(2026, 11, 15), points=points,
               pindex={n: i for i, n in enumerate(names)}, steps=steps)
    nlev = ML_LEVELS[1] - ML_LEVELS[0] + 1
    z = np.linspace(6000, 300, nlev)
    b.hfl = np.repeat(z[:, None], npts, axis=1)
    b.hsurf = np.full(npts, 250.0)
    pm = np.full((13, npts), 101300.0, np.float32)
    pm[:, b.pindex["st.LUG"]] = pmsl_south * 100
    pm[:, b.pindex["st.SMA"]] = pmsl_north * 100
    b.sfc = {"PMSL": pm}
    temp = np.repeat((15 - 0.0065 * z + 273.15)[:, None], npts, axis=1)
    for pid in units["passes"]:
        temp[:, b.pindex[f"pass.{pid}.north"]] += t_north - (15 - 0.0065 * 2000)
        temp[:, b.pindex[f"pass.{pid}.south"]] += t_south - (15 - 0.0065 * 2000)
    b.ml = {
        "T": np.repeat(temp[None], n_ml, axis=0).astype(np.float32),
        "U": np.full((n_ml, nlev, npts), u, np.float32),
        "V": np.full((n_ml, nlev, npts), v, np.float32),
        "QV": np.full((n_ml, nlev, npts), 0.004, np.float32),
        "P": np.repeat(np.linspace(47000, 98000, nlev)[None, :, None], n_ml, axis=0).repeat(npts, axis=2).astype(np.float32),
    }
    return b


def _ctx(b, unit, kind="valley"):
    return base.Ctx(b, load_units(), engine.load_catalog(), {"wind": {}, "tamp": {}}, unit, kind)


def test_foehn_day_reusstal():
    """Föhntag (wie 15.11.2026): Südüberdruck 6 hPa, Luv 3 °C kühler -> Alarm im Reusstal."""
    b = _bundle(pmsl_south=1016, pmsl_north=1010, t_north=2.0, t_south=-1.0)
    ctx = _ctx(b, "reusstal")
    o4 = foehn.O4(ctx)
    assert {e.status for e in o4.entries} == {ALARM}
    o7 = foehn.O7(ctx)
    assert {e.status for e in o7.entries} == {ALARM}
    # Leventina liegt im Luv -> keine Alarmzeichen, günstig
    ctx_s = _ctx(b, "leventina")
    assert {e.status for e in foehn.O4(ctx_s).entries} == {NEUTRAL}
    assert {e.status for e in foehn.OG(ctx_s).entries} == {GUENSTIG}


def test_foehn_warn_threshold():
    b = _bundle(pmsl_south=1013.3, pmsl_north=1010.0, t_north=1.4, t_south=0.0)
    ctx = _ctx(b, "reusstal")
    assert {e.status for e in foehn.O4(ctx).entries} == {ACHTUNG}
    assert {e.status for e in foehn.O7(ctx).entries} == {ACHTUNG}


def test_bise_day_wind():
    """Hochdrucktag mit schwacher Bise (wie 14.11.2026): 10 km/h aus NE -> kein Alarm, kein Föhn."""
    # 10 km/h aus 45° (u, v positiv nach Osten/Norden; Wind aus NE weht nach SW)
    spd = 10 / 3.6
    u = v = -spd / np.sqrt(2)
    b = _bundle(pmsl_south=1024, pmsl_north=1025, t_north=1.0, t_south=1.0, u=u, v=v)
    ctx = _ctx(b, "westmittelland", kind="region")
    u2 = wind.U2(ctx)
    assert {e.status for e in u2.entries} == {NEUTRAL}
    assert "km/h" in u2.entries[0].value
    ctx_v = _ctx(b, "reusstal")
    assert {e.status for e in foehn.O4(ctx_v).entries} == {NEUTRAL}
    assert {e.status for e in foehn.OG(ctx_v).entries} == {GUENSTIG}


def test_strong_wind_alarm():
    b = _bundle(u=10.0, v=0.0)  # 36 km/h aus Westen
    ctx = _ctx(b, "jura", kind="region")
    assert {e.status for e in wind.U2(ctx).entries} == {ALARM}


# ------------------------------------------------- Höhenbezug der Checks
def _with_profile(b, temps_by_step):
    """Temperaturprofil (Funktion z -> °C) je ML-Schritt für alle Punkte setzen."""
    for i, f in enumerate(temps_by_step):
        b.ml["T"][i] = np.vectorize(f)(b.hfl) + 273.15
    return b


def test_u2_ignores_wind_above_flight_ceiling():
    """Jura: Flughöhen-Grenze 2400 m. Starker Wind nur weit oben zählt nicht."""
    b = _bundle(n_ml=1)
    z = b.hfl
    b.ml["U"][:] = np.where(z > 3500, 20.0, 1.0)  # 72 km/h über 3500 m, sonst 3.6 km/h
    ctx = _ctx(b, "jura", kind="region")
    assert {e.status for e in wind.U2(ctx).entries} == {NEUTRAL}
    # in einer hohen Region (Berner Oberland, Grenze 4500 m) zählt derselbe Wind
    assert {e.status for e in wind.U2(_ctx(b, "bo_ost", kind="region")).entries} == {ALARM}


def test_w6_ignores_cold_pool_but_flags_sinking_inversion():
    from wingbrief.checks import gewitter
    std = lambda z: 15 - 0.0065 * z
    def inv(base):
        return lambda z: std(z) + (3.0 if z >= base + 200 else (3.0 * (z - base) / 200 if z >= base else 0.0))
    # Kaltluftsee: Inversion knapp über Grund (250 m) bei 700 m, sinkt auf 400 m -> zählt nicht
    b = _with_profile(_bundle(n_ml=25), [inv(700)] + [std] * 23 + [inv(400)])
    b.steps["ml"] = list(range(0, 25))
    st = {e.status for e in gewitter.W6(_ctx(b, "zentralschweiz", kind="region")).entries}
    assert ALARM not in st
    # Höheninversion auf Flughöhe sinkt von 2600 auf 2200 m in 24 h -> Alarm
    b = _with_profile(_bundle(n_ml=25), [inv(2600)] + [std] * 23 + [inv(2200)])
    b.steps["ml"] = list(range(0, 25))
    res = gewitter.W6(_ctx(b, "zentralschweiz", kind="region"))
    assert res.entries[-1].status == ALARM and "sinkt" in res.entries[-1].value


def test_f6_level_above_high_ground():
    from wingbrief.checks import fronten
    b = _bundle(n_ml=25)
    b.steps["ml"] = list(range(0, 25))
    b.hsurf[:] = 1765.0  # Engadin: Talpunkt über 1500 m
    b.hfl = np.maximum(b.hfl, 1765.0 + np.linspace(4000, 10, b.hfl.shape[0])[:, None])
    res = fronten.F6(_ctx(b, "engadin", kind="region"))
    assert res.entries[-1].status != KEINE


# ------------------------------------- Voraussetzungen der Alarmzeichen
def _uv_from(direction, kmh):
    """u, v (m/s) für Wind aus `direction` Grad mit `kmh`."""
    sp = kmh / 3.6
    rad = np.deg2rad(direction)
    return -sp * np.sin(rad), -sp * np.cos(rad)


def test_o7_needs_foehn_flow():
    """Engelbergertal 29.11.: Süden 3 °C kälter, aber NW-Wind und Δp nur 1 hPa -> kein Föhn."""
    u, v = _uv_from(315, 9)
    b = _bundle(pmsl_south=1011, pmsl_north=1010, t_north=2.0, t_south=-1.0, u=u, v=v)
    res = foehn.O7(_ctx(b, "reusstal"))
    assert {e.status for e in res.entries} == {NEUTRAL}
    assert "keine Föhnströmung" in res.entries[0].value and "Luv 3.0 °C kühler" in res.entries[0].value
    # Südwind über dem Kamm (seichter Föhn, Δp klein) -> Alarm
    u, v = _uv_from(180, 15)
    b = _bundle(pmsl_south=1011, pmsl_north=1010, t_north=2.0, t_south=-1.0, u=u, v=v)
    assert {e.status for e in foehn.O7(_ctx(b, "reusstal")).entries} == {ALARM}


def test_o2_downvalley_wind_without_foehn():
    """Goms: 40 km/h aus Osten weht talauswärts, ist aber kein Föhn (Δp 0)."""
    u, v = _uv_from(80, 40)
    b = _bundle(pmsl_south=1010, pmsl_north=1010, u=u, v=v)
    res = foehn.O2(_ctx(b, "goms"))
    assert {e.status for e in res.entries} == {NEUTRAL}
    assert "kein Föhn" in res.entries[0].value
    # Reusstal: 40 km/h aus Süden talauswärts -> Föhnkanal, Alarm
    u, v = _uv_from(175, 40)
    b = _bundle(pmsl_south=1010, pmsl_north=1010, u=u, v=v)
    assert {e.status for e in foehn.O2(_ctx(b, "reusstal")).entries} == {ALARM}


def _inv_profile(base_m):
    std = lambda z: 15 - 0.0065 * z
    return lambda z: std(z) + (3.0 if z >= base_m + 200 else (3.0 * (z - base_m) / 200 if z >= base_m else 0.0))


def test_r10_only_with_thermal_valley_wind():
    from wingbrief.checks import regiowind
    # Inversion bei 1500 m unter der Kretenhöhe; 15.11. 13 Uhr -> Winter, kein Alarm
    b = _with_profile(_bundle(n_ml=1), [_inv_profile(1500)])
    b.run = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
    res = regiowind.R10(_ctx(b, "reusstal"))
    assert res.entries[0].status == NEUTRAL and "kein thermischer Talwind" in res.entries[0].value
    # gleiche Lage am 15.7. 13 Uhr -> Alarm; am Morgen (07 Uhr) nicht
    b.run = datetime(2026, 7, 15, 11, tzinfo=timezone.utc)
    assert regiowind.R10(_ctx(b, "reusstal")).entries[0].status == ALARM
    b.run = datetime(2026, 7, 15, 5, tzinfo=timezone.utc)
    assert regiowind.R10(_ctx(b, "reusstal")).entries[0].status == NEUTRAL


def test_thermal_window():
    from wingbrief.checks import regiowind
    assert regiowind._thermal(datetime(2026, 7, 15, 12, tzinfo=timezone.utc))[0]
    assert not regiowind._thermal(datetime(2026, 7, 15, 20, tzinfo=timezone.utc))[0]  # 22 Uhr
    assert not regiowind._thermal(datetime(2026, 11, 29, 12, tzinfo=timezone.utc))[0]


def _flat_low(b, run):
    b.run = run
    b.sfc["PMSL"][:] = 101000.0
    return b


def test_w2_only_in_storm_season():
    from wingbrief.checks import gewitter
    b = _flat_low(_bundle(n_ml=1), datetime(2026, 11, 15, 12, tzinfo=timezone.utc))
    res = gewitter.W2(_ctx(b, "zentralschweiz", kind="region"))
    assert res.entries[0].status == NEUTRAL and "Saison" in res.entries[0].value
    b = _flat_low(_bundle(n_ml=1), datetime(2026, 7, 15, 12, tzinfo=timezone.utc))
    assert gewitter.W2(_ctx(b, "zentralschweiz", kind="region")).entries[0].status == ALARM


def test_w8_pressure_rise_counts_also_with_precipitation():
    """SHV: Druckanstieg = Subsidenz, auch hinter einer Front mit Niederschlag."""
    from wingbrief.checks import gewitter
    b = _bundle(n_ml=1)
    b.steps["sfc"] = list(range(0, 25))
    pm = np.full((25, b.hsurf.size), 101000.0, np.float32)
    pm[-1] = 101500.0  # +5 hPa in 24 h
    b.sfc["PMSL"] = pm
    b.area_cover["reg.zentralschweiz"] = np.full(25, 0.6)
    assert gewitter.W8(_ctx(b, "zentralschweiz", kind="region")).entries[-1].status == ALARM


# ---------------------------------------------- Regeln nach SHV-Wortlaut
def _f3_bundle(rise_hpa):
    """Westwind 40 km/h, Druckminimum bei Stunde 12, danach Anstieg um rise_hpa in 12 h."""
    u, v = _uv_from(270, 40)
    b = _bundle(u=u, v=v, n_ml=1)
    b.steps["sfc"] = list(range(0, 37))
    b.steps["ml"] = [12]
    n = b.hsurf.size
    h = np.arange(37, dtype=float)
    prof = np.where(h <= 12, 1025 - 0.05 * h, 1024.4 + rise_hpa * np.minimum(h - 12, 12) / 12)
    b.sfc["PMSL"] = np.repeat((prof * 100)[:, None], n, axis=1).astype(np.float32)
    b.area_cover["west.zentralschweiz"] = np.zeros(37)
    b.area_cover["reg.zentralschweiz"] = np.zeros(37)
    return b


def test_f3_ignores_diurnal_pressure_wave():
    from wingbrief.checks import fronten
    res = fronten.F3(_ctx(_f3_bundle(1.0), "zentralschweiz", kind="region"))
    assert res.entries[0].status == NEUTRAL  # 1 hPa = Tagesgang
    res = fronten.F3(_ctx(_f3_bundle(4.0), "zentralschweiz", kind="region"))
    assert res.entries[0].status == ALARM and "Front: Druck +4.0 hPa" in res.entries[0].value


def test_f2_ensemble_needs_approach():
    from wingbrief.checks import fronten
    b = _bundle(n_ml=1)
    b.area_cover["west.zentralschweiz"] = np.zeros(13)
    b.area_cover["reg.zentralschweiz"] = np.zeros(13)
    b.steps["ens"] = [0, 6, 12]
    b.steps["ens_valid"] = [6, 12]
    m = 10
    b.ens_cover["west.zentralschweiz"] = np.full((m, 2), 0.6)
    b.ens_cover["reg.zentralschweiz"] = np.zeros((m, 2))  # Niederschlag im Westen, Region bleibt trocken
    res = fronten.F2(_ctx(b, "zentralschweiz", kind="region"))
    assert res.entries[-1].ens[0] == 0.0
    b.ens_cover["reg.zentralschweiz"][:, 1] = 0.5  # Region wird nass -> zieht her
    res = fronten.F2(_ctx(b, "zentralschweiz", kind="region"))
    assert res.entries[-2].ens[0] == 1.0


def _w6_bundle(f):
    b = _with_profile(_bundle(n_ml=1), [f])
    return gewitter_ctx(b)


def gewitter_ctx(b):
    return _ctx(b, "zentralschweiz", kind="region")


def test_w6_too_labile_alone_is_alarm():
    """SHV: Labilität ≥ 0.8 °C/100 m auf Flughöhe ist ein eigenes Alarmzeichen, ohne stabile Schicht darüber."""
    from wingbrief.checks import gewitter
    res = gewitter.W6(_w6_bundle(lambda z: 15 - 0.009 * z))
    assert res.entries[0].status == ALARM and "zu hohe Labilität" in res.entries[0].value


def test_w6_labile_under_stable_layer():
    """0.75 °C/100 m bis 2500 m, darüber Inversion -> Alarm; ohne Inversion -> kein Alarm."""
    from wingbrief.checks import gewitter
    def capped(z):
        return 15 - 0.0075 * min(z, 2500) + (0.004 * (z - 2500) if 2500 < z <= 2800 else (1.2 if z > 2800 else 0))
    res = gewitter.W6(_w6_bundle(capped))
    assert res.entries[0].status == ALARM and "stösst" in res.entries[0].value
    res = gewitter.W6(_w6_bundle(lambda z: 15 - 0.0075 * z))
    assert res.entries[0].status == NEUTRAL


def _r8_ctx(cover):
    from wingbrief.checks import regiowind
    b = _bundle(n_ml=1)
    day = datetime(2026, 7, 14, 22, tzinfo=timezone.utc)  # 15.7. 00 Uhr Ortszeit
    b.run, b.today = day, date(2026, 7, 15)
    b.steps["sfc"] = list(range(0, 24))
    ts = [day + timedelta(hours=h) for h in range(24)]
    b.lf = {"ALT": {"tre200h0": (ts, np.full(24, 15.0) + np.linspace(0, 2, 24))}}  # Amplitude 2 K
    b.area_cover["reg.zentralschweiz"] = np.full(24, cover)
    ctx = base.Ctx(b, load_units(), engine.load_catalog(), {"wind": {}, "tamp": {"ALT": {"7": [6.0, 8.0, 10.0]}}},
                   "reusstal", "valley")
    return regiowind.R8(ctx)


def test_r8_only_on_dry_days():
    assert _r8_ctx(0.0).entries[0].status == ALARM
    res = _r8_ctx(0.5)
    assert res.entries[0].status == NEUTRAL and "kein Hinweis auf Kaltluft" in res.entries[0].value


def test_o7_shallow_foehn_by_pressure():
    """Seichter Föhn: Δp 2.5 hPa, Höhenwind schwach aus NW, Luv 3 °C kühler -> Alarm."""
    u, v = _uv_from(315, 5)
    b = _bundle(pmsl_south=1012.5, pmsl_north=1010, t_north=2.0, t_south=-1.0, u=u, v=v)
    assert {e.status for e in foehn.O7(_ctx(b, "reusstal")).entries} == {ALARM}


def test_o4_compares_rounded_pressure_difference():
    """Entscheid auf dem angezeigten 0.1-hPa-Wert: 3.96 -> «+4.0 hPa» = Alarm, 3.94 -> «+3.9 hPa» = Achtung."""
    ctx = _ctx(_bundle(pmsl_south=1013.96, pmsl_north=1010.0), "reusstal")
    o4 = foehn.O4(ctx)
    assert {e.status for e in o4.entries} == {ALARM}
    assert "+4.0 hPa" in o4.entries[0].value
    ctx = _ctx(_bundle(pmsl_south=1013.94, pmsl_north=1010.0), "reusstal")
    assert {e.status for e in foehn.O4(ctx).entries} == {ACHTUNG}


def _u5_ctx(last_dp):
    b = _bundle()
    pm = b.sfc["PMSL"]
    pm[:, b.pindex["st.KLO"]] = 101000.0
    pm[:, b.pindex["st.GVE"]] = 101190.0
    pm[-1, b.pindex["st.GVE"]] = (1010.0 + last_dp) * 100
    return _ctx(b, "westmittelland", kind="region")


def test_u5_compares_rounded_pressure_difference():
    """SHV «> 2 hPa, zunehmend»: 2.04 wird als «+2.0» angezeigt und zählt nicht, 2.06 («+2.1») schon."""
    last = wind.U5(_u5_ctx(2.04)).entries[-1]
    assert last.status == NEUTRAL and "+2.0 hPa" in last.value
    assert wind.U5(_u5_ctx(2.06)).entries[-1].status == ALARM


def _fg_bundle(ns_hpa=0.0, wind=0.0, fall_hpa=0.0, rain=0.0):
    b = _bundle(u=wind / 3.6)
    pm = b.sfc["PMSL"]
    pm[:] = 103400.0
    pm -= np.linspace(0, fall_hpa * 100, 13)[:, None].astype(np.float32)  # Druckfall über 12 h
    pm[:, b.pindex["st.LUG"]] = pm[:, b.pindex["st.SMA"]] + ns_hpa * 100
    b.sfc["U_10M"] = np.full_like(pm, wind / 3.6)
    b.sfc["V_10M"] = np.zeros_like(pm)
    b.area_cover["reg.zentralschweiz"] = np.full(13, rain)
    return b


def test_fg_follows_shv_wording():
    """«ausgeprägte Hochdrucklage, stabile Wetterlage, wenig Wind» – Druckdifferenzen zählen nicht (U5/O4)."""
    fg = lambda b: {e.status for e in fronten.FG(_ctx(b, "zentralschweiz", kind="region")).entries}
    assert fg(_fg_bundle(ns_hpa=-4.2)) == {GUENSTIG}
    assert fg(_fg_bundle(wind=20)) == {NEUTRAL}
    assert fg(_fg_bundle(fall_hpa=4)) == {NEUTRAL}  # nicht stabil
    assert fg(_fg_bundle(rain=0.3)) == {NEUTRAL}


def _wg_ctx(month, clct, inv=False):
    b = _bundle()
    b.run = datetime(2026, month, 15, 9, tzinfo=timezone.utc)
    b.today = b.run.date()
    b.area_cover["reg.zentralschweiz"] = np.zeros(13)
    b.sfc["CLCT"] = np.full_like(b.sfc["PMSL"], clct)
    if inv:
        z = b.hfl[:, 0]
        b.ml["T"][:] += np.where((z > 2200) & (z < 2600), 5.0, 0.0)[None, :, None].astype(np.float32)
    else:
        b.ml["QV"][:] = 0.009  # feucht: kein trockenes Profil
    return gewitter_ctx(b)


def test_wg_season_sun_and_inversion():
    from wingbrief.checks import gewitter
    st = lambda c: {e.status for e in gewitter.WG(c).entries}
    assert st(_wg_ctx(12, clct=90)) == {GUENSTIG}  # Winter: keine Wärmegewitter
    assert st(_wg_ctx(7, clct=80, inv=True)) == {NEUTRAL}  # nicht sonnig
    assert st(_wg_ctx(7, clct=10, inv=True)) == {GUENSTIG}
    assert st(_wg_ctx(7, clct=10)) == {NEUTRAL}  # sonnig, aber weder Inversion noch trockene Luft


def test_rg_little_sunshine():
    from wingbrief.checks import regiowind
    def rg(clct):
        b = _bundle()
        b.run = datetime(2026, 7, 15, 5, tzinfo=timezone.utc)
        b.today = b.run.date()
        b.sfc["TOT_PREC"] = np.zeros_like(b.sfc["PMSL"])
        b.sfc["SNOWC"] = np.zeros_like(b.sfc["PMSL"])
        b.sfc["CLCT"] = np.full_like(b.sfc["PMSL"], clct)
        return {e.status for e in regiowind.RG(_ctx(b, "engelbergertal")).entries}
    assert rg(90) == {GUENSTIG}
    assert rg(20) == {NEUTRAL}
