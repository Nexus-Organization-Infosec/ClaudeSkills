"""WEDGE-1 air + heat simulation (2026-12-13, owner: "an air simulation through the device that also simulates the chip getting hot").

Two layers, both plain numpy:
 1. NETWORK (numbers): every fan is a blower curve  dP = Pmax * (1 - (Q/Qmax)^2)  working against its intake + exhaust path:
    vent openings (orifice, Cd 0.6), mesh screens, duct bends (K * dynamic pressure) and the fin stack (laminar plate channels).
    The operating point gives the airflow; the fin stack's NTU gives how much heat that air takes; the chip temperature follows
    from the chain chip -> TIM / cold plate -> heat pipe -> fins -> air. Hot exhaust sucked back into a nearby intake raises the
    intake temperature (recirculation, falls off with the distance between the two openings).
 2. FLOW PICTURE (qualitative): a 2D lattice-Boltzmann (D2Q9) slice of the case at fan height, built from tools/internals.py
    (parts that cut the slice are walls), the case wall with the scenario's vents open, fans as momentum sources, fin stacks as
    porous heat sources, plus a temperature field carried by the flow. Writes a PNG: speed + streak lines + temperature.

    python tools/airsim.py                      # all scenarios, table + render/airsim/<scenario>.png
    python tools/airsim.py --only A,D --no-flow # numbers only
Every number here is an estimate from typical part data (marked ASSUMED below); it ranks layouts, it does not replace a test.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RHO, CP, MU, KAIR = 1.16, 1007.0, 1.85e-5, 0.0263          # air at ~30 C

# ---------------------------------------------------------------- parts (ASSUMED typical data, change here)
FANS = {   # blower curves at 5 V: max flow (L/s), max static pressure (Pa)
    "fan1": dict(name="fan 1 Delta KDB0305HA3-00 (30 x 30 x 3.5 blower, right; owner 12-13)", qmax=0.45, pmax=236.0),   # datasheet: 0.95 CFM, 235.6 Pa, 42 dBA @ 12,500 rpm
    "fan1_old": dict(name="fan 1 generic 30 x 30 x 6 (until 12-13)", qmax=0.18, pmax=80.0),
    "fan2": dict(name="fan 2 (25 x 25 x 6 blower, left grip)", qmax=0.12, pmax=60.0),
}
FINS = {   # copper fin stacks: flow length L (along the air), width W (across), height H, fin pitch, fin thickness (mm)
    "fin1": dict(L=9.8, W=26.0, H=5.6, pitch=1.0, t=0.15),
    "fin2": dict(L=8.0, W=20.0, H=5.6, pitch=1.0, t=0.15),
}
VENTS = {  # opening types: (width, height) mm per slot, open fraction (mesh), discharge coefficient
    "slot_top": (1.6, 5.8, 1.0), "slot_corner": (1.6, 5.8, 1.0), "slot_row": (1.6, 5.5, 1.0), "slot_side": (1.4, 4.8, 1.0),
    "slot_bottom_mesh": (1.6, 6.5, 0.5),
}
CHIP = dict(power=7.0, r_jc_tim=0.9, r_pipe=0.6, share={"fin1": 0.6, "fin2": 0.4})   # RK3576 sustained W; K/W; heat split
T_AMB = 25.0
CHIP_LIMIT = 85.0          # junction throttles here (RK3576 thermal trip ~ 85..95 C)


def orifice_k(area_mm2, cd=0.6):
    """dP = k * Q^2 for an opening (Q in m3/s)."""
    a = area_mm2 * 1e-6
    return RHO / (2 * (cd * a) ** 2)


def path_k(openings):
    """openings in parallel: list of (vent type, count)."""
    a = sum(VENTS[v][0] * VENTS[v][1] * VENTS[v][2] * n for v, n in openings)
    return orifice_k(a), a


def fin_dp_coef(f):
    """laminar parallel-plate channels: dP = c * Q (linear)."""
    g = (f["pitch"] - f["t"]) * 1e-3
    n = f["W"] / f["pitch"]
    area = n * g * f["H"] * 1e-3
    # dP = 12 mu L V / g^2,  V = Q / area
    return 12 * MU * (f["L"] * 1e-3) / g ** 2 / area, area


def fin_ua(f, q):
    """heat transfer of the fin stack at flow q (W/K): plate channels, Nu 7.54 (both plates heated, developed), fin efficiency."""
    g = (f["pitch"] - f["t"]) * 1e-3
    dh = 2 * g
    h = 7.54 * KAIR / dh
    n = f["W"] / f["pitch"]
    area = 2 * n * (f["L"] * 1e-3) * (f["H"] * 1e-3)
    m = math.sqrt(2 * h / (400 * f["t"] * 1e-3))                    # copper fin efficiency, half-height fin
    eta = math.tanh(m * f["H"] * 1e-3 / 2) / (m * f["H"] * 1e-3 / 2)
    ua = h * area * eta
    mcp = RHO * q * CP
    eff = 1 - math.exp(-ua / mcp) if mcp > 0 else 0
    return eff * mcp                                                # effective conductance fin -> air (W/K)


def operating_point(fan, k_in, k_out, c_fin, k_bends):
    """solve Pmax (1 - (Q/Qmax)^2) = (k_in + k_out + k_bends) Q^2 + c_fin Q  for Q (m3/s)."""
    qmax = fan["qmax"] * 1e-3
    a = fan["pmax"] / qmax ** 2 + k_in + k_out + k_bends
    b = c_fin
    c = -fan["pmax"]
    q = (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)
    return q, fan["pmax"] * (1 - (q / qmax) ** 2)


def dyn_k(area_mm2):
    a = area_mm2 * 1e-6
    return RHO / (2 * a * a)


def run_network(sc):
    out = {"fans": {}}
    heat_paths = []
    for fid, cfg in sc["fans"].items():
        fan = dict(FANS[fid]); s_v = sc.get("fan_speed", 1.0)       # quiet mode: lower speed -> flow ~ rpm, pressure ~ rpm^2
        fan["qmax"] *= s_v; fan["pmax"] *= s_v ** 2
        k_in, a_in = path_k(cfg["intake"])
        k_out, a_out = path_k(cfg["exhaust"])
        fin = FINS[cfg["fin"]]
        c_fin, a_fin = fin_dp_coef(fin)
        k_b = sum(kb * dyn_k(ad) for kb, ad in cfg.get("bends", []))      # duct bends: (K, duct cross-section mm2)
        k_b += cfg.get("path_k", 0.0) * dyn_k(cfg.get("path_area", 100.0))  # long internal path (e.g. past the battery)
        q, dp = operating_point(fan, k_in, k_out, c_fin, k_b)
        rec = cfg.get("recirc", 0.0)
        out["fans"][fid] = dict(name=fan["name"], q_ls=q * 1e3, q_cfm=q * 2118.88, dp=dp, a_in=a_in, a_out=a_out,
                                v_out=q / (a_out * 1e-6) if a_out else 0, recirc=rec)
        heat_paths.append((cfg["fin"], fin_ua(fin, q), rec))
    # chip temperature: pipes in parallel to their fin stacks; recirculation heats the intake by rec * exhaust rise
    share = sc.get("share", CHIP["share"])
    paths = [(f, ua, rec) for f, ua, rec in heat_paths if share.get(f, 0) > 0]
    # conductance from the cold plate through each pipe + fin to air: 1 / (r_pipe + 1/ua_eff); recirc lowers the useful dT
    g_tot = 0.0
    for f, ua, rec in paths:
        ua_eff = ua * (1 - rec)
        g_tot += 1.0 / (CHIP["r_pipe"] + 1.0 / max(ua_eff, 1e-6))
    if sc.get("case"):   # heat pipes pressed onto the CNC alu back plate (thermal pad): the whole shell radiates + convects
        cs = sc["case"]; ua_case = cs["area_m2"] * cs["h"]
        g_tot += 1.0 / (cs["r_contact"] + 1.0 / ua_case)
    p = sc.get("power", CHIP["power"])
    t_amb = sc.get("t_amb", T_AMB); r_jc = sc.get("r_jc", CHIP["r_jc_tim"])
    t_plate = t_amb + p / g_tot if g_tot > 0 else float("inf")
    t_chip = t_plate + p * r_jc
    out.update(t_chip=t_chip, t_plate=t_plate, power=p,
               max_power=(CHIP_LIMIT - t_amb) / (r_jc + 1.0 / g_tot) if g_tot > 0 else 0)
    return out


# ---------------------------------------------------------------- scenarios
SCEN = {
 "A": dict(title="A - today: fan 1 in = right side 3 slots, out = 2 top slots + 7 corner; fan 2 in = bottom-left mesh, out = left side 3 slots",
           fans={"fan1": dict(fin="fin1", intake=[("slot_side", 3)], exhaust=[("slot_top", 2), ("slot_corner", 7)], recirc=0.03),
                 "fan2": dict(fin="fin2", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_side", 3)], recirc=0.05)},
           flow=dict(open=["side_r", "top2", "corner_r", "mesh_l", "side_l"])),
 "B": dict(title="B - owner: fan 1 out = right 5-slot row (duct, 2 bends) + 7 corner, top 2 closed; side slots kept",
           fans={"fan1": dict(fin="fin1", intake=[("slot_side", 3)], exhaust=[("slot_row", 5), ("slot_corner", 7)],
                              bends=[(0.6, 70.0), (0.6, 70.0)], recirc=0.03),
                 "fan2": dict(fin="fin2", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_side", 3)], recirc=0.05)},
           flow=dict(open=["side_r", "row_r", "corner_r", "mesh_l", "side_l"])),
 "C": dict(title="C - no side slots, fan 2 stays bottom-left: fan 2 has NO exit (shown for completeness: it would stall)",
           fans={"fan1": dict(fin="fin1", intake=[("slot_corner", 7)], exhaust=[("slot_row", 5)], bends=[(0.6, 70.0), (0.6, 70.0)], recirc=0.25),
                 "fan2": dict(fin="fin2", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_side", 0.05)], recirc=0.0)},
           flow=dict(open=["corner_r", "row_r", "mesh_l"])),
 "D": dict(title="D - no side slots, fan 2 moved top-left: fan 2 out = left 5-slot row + 7 mirrored corner slots, in = bottom-left mesh "
                 "(long path past the left battery); fan 1 in = right corner, out = right 5-slot row",
           fans={"fan1": dict(fin="fin1", intake=[("slot_corner", 7)], exhaust=[("slot_row", 5)], bends=[(0.6, 70.0), (0.6, 70.0)], recirc=0.25),
                 "fan2": dict(fin="fin2", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_row", 5), ("slot_corner", 7)],
                              path_k=4.0, path_area=60.0, recirc=0.05)},
           flow=dict(open=["corner_r", "row_r", "mesh_l", "row_l", "corner_l"])),
 "E": dict(title="E - no side slots, fan 2 removed: both heat pipes to fin stack 1 (one bigger stack), fan 1 in = bottom-left mesh "
                 "through the case, out = right 5-slot row + 7 corner",
           fans={"fan1": dict(fin="fin1", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_row", 5), ("slot_corner", 7)],
                              bends=[(0.6, 70.0), (0.6, 70.0)], path_k=3.0, path_area=120.0, recirc=0.0)},
           share={"fin1": 1.0}, flow=dict(open=["mesh_l", "row_r", "corner_r"])),
 "F": dict(title="F - side slots removed, fan 1 in = left 5-slot row (fresh air across the top), out = right 5-slot row + 7 corner; "
                 "fan 2 stays bottom-left and blows out of the left corner (7 new corner slots, mirrored)",
           fans={"fan1": dict(fin="fin1", intake=[("slot_row", 5)], exhaust=[("slot_row", 5), ("slot_corner", 7)],
                              bends=[(0.6, 70.0), (0.6, 70.0)], path_k=2.0, path_area=150.0, recirc=0.0),
                 "fan2": dict(fin="fin2", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_corner", 7)], path_k=1.5, path_area=80.0, recirc=0.03)},
           flow=dict(open=["row_l", "row_r", "corner_r", "mesh_l", "corner_lb"])),
 "G": dict(title="G (CHOSEN 2026-12-13) - no side / top slots; fan 1 in = 7 new bottom-right corner slots (next to its downward inlet), "
                 "out = right 5-slot row (duct) + 7 top-right corner; fan 2 in = bottom-left mesh, out = 7 new bottom-left corner slots; "
                 "top-left corner + left row passive (look)",
           fans={"fan1": dict(fin="fin1", intake=[("slot_corner", 7)], exhaust=[("slot_row", 5), ("slot_corner", 7)],
                              bends=[(0.6, 70.0), (0.6, 70.0)], path_k=0.8, path_area=100.0, recirc=0.02),
                 "fan2": dict(fin="fin2", intake=[("slot_bottom_mesh", 5)], exhaust=[("slot_corner", 7)], path_k=1.5, path_area=80.0, recirc=0.03)},
           flow=dict(open=["corner_rb", "row_r", "corner_r", "mesh_l", "corner_lb", "corner_l", "row_l"])),
 "H": dict(title="H - G + both heat pipes pressed onto the alu back plate (1 mm thermal pad): the shell becomes the heatsink",
           fans=None, case=dict(area_m2=0.051, h=10.5, r_contact=1.1)),
 "I": dict(title="I - H with quiet fans (about 65 % speed, ~9 dB quieter)", fans=None, case=dict(area_m2=0.051, h=10.5, r_contact=1.1), fan_speed=0.65),
 "J": dict(title="J - I + phase-change pad on the SoC (PTM7950 class, r_jc 0.9 -> 0.6 K/W)", fans=None, case=dict(area_m2=0.051, h=10.5, r_contact=1.1), fan_speed=0.65, r_jc=0.6),
 "J35": dict(title="J at 35 C room (hot day)", fans=None, case=dict(area_m2=0.051, h=10.5, r_contact=1.1), fan_speed=0.65, r_jc=0.6, t_amb=35.0),
 "Jidle": dict(title="J at idle (2.5 W)", fans=None, case=dict(area_m2=0.051, h=10.5, r_contact=1.1), fan_speed=0.65, r_jc=0.6, power=2.5),
}


# ---------------------------------------------------------------- 2D flow picture (lattice Boltzmann, qualitative)
for _k in ("H", "I", "J", "J35", "Jidle"):   # same blowers, slots and ducts as G
    SCEN[_k]["fans"] = SCEN["G"]["fans"]; SCEN[_k]["flow"] = SCEN["G"]["flow"]


def flow_picture(key, sc, out_png, z=13.0, dx=1.0, steps=5000):
    sys.path.insert(0, HERE)
    import internals
    W2, H2 = 196.0, 86.0
    nx, ny = int(W2 / dx), int(H2 / dx)
    X = (np.arange(nx) + 0.5) * dx - W2 / 2
    Y = (np.arange(ny) + 0.5) * dx - H2 / 2
    XX, YY = np.meshgrid(X, Y, indexing="ij")

    def inside(x, y, inset):   # rounded-rect plan R22 centred, inset by the wall
        cx = np.clip(np.abs(x), 0, W2 / 2 - 22)
        cy = np.clip(np.abs(y), 0, H2 / 2 - 22)
        return np.hypot(np.abs(x) - cx, np.abs(y) - cy) <= 22 - inset

    solid = ~inside(XX, YY, 2.0)
    porous = np.zeros_like(solid)
    heat = np.zeros(solid.shape)
    for c in internals.comps("cnc"):
        if "p0" not in c:
            continue
        p0, p1 = c["p0"], c["p1"]
        if not (p0[2] <= z <= p1[2]):
            continue
        m = (XX >= p0[0]) & (XX <= p1[0]) & (YY >= p0[1]) & (YY <= p1[1])
        n = c["name"]
        if n.startswith("fin_stack") or n.startswith("fin2") or "fin_" in n:
            porous |= m
            heat[m] = 1.0
        elif n.startswith("blower"):
            continue
        else:
            solid |= m
    # vents: open strips through the wall
    V = {"side_r": [(96.5, y, 1.6) for y in (-31, -28.6, -26.2)], "side_l": [(-96.5, y, 1.6) for y in (-31, -28.6, -26.2)],
         "top2": [(x, 42.0, 1.6) for x in (68.5, 71.5)], "row_r": [(x, 42.0, 1.6) for x in (53, 56, 59, 62, 65)],
         "row_l": [(x, 42.0, 1.6) for x in (-61.5, -58.5, -55.5, -52.5, -49.5)],
         "corner_r": [(76 + 21 * math.cos(math.radians(a)), 21 + 21 * math.sin(math.radians(a)), 1.6) for a in range(12, 61, 8)],
         "corner_l": [(-76 - 21 * math.cos(math.radians(a)), 21 + 21 * math.sin(math.radians(a)), 1.6) for a in range(12, 61, 8)],
         "corner_lb": [(-76 - 21 * math.cos(math.radians(a)), -21 - 21 * math.sin(math.radians(a)), 1.6) for a in range(12, 61, 8)],
         "corner_rb": [(76 + 21 * math.cos(math.radians(a)), -21 - 21 * math.sin(math.radians(a)), 1.6) for a in range(12, 61, 8)],
         "mesh_l": [(x, -42.0, 1.6) for x in (-76.0, -73.1, -70.2, -67.3, -64.4)]}
    opening = np.zeros_like(solid)
    for k in sc["flow"]["open"]:
        for (vx, vy, w) in V[k]:
            m = (np.hypot(XX - vx, YY - vy) <= 2.6) & ~inside(XX, YY, 2.0) & inside(XX, YY, -1.0)   # cut through the wall ring
            opening |= m
    solid &= ~opening
    outside = ~inside(XX, YY, -0.5) & ~solid
    # fans: momentum boxes at the blower outlets (direction from internals notes)
    fanbox = []
    if "fan1" in sc["fans"]:
        fanbox.append(((58, 84, 12, 18), (0.0, 1.0)))          # fan 1 outlet +y into fin stack 1
    if "fan2" in sc["fans"]:
        if any(k in sc["flow"]["open"] for k in ("row_l", "corner_l")):
            fanbox.append(((-80, -55, 20, 26), (0.0, 1.0)))    # moved up: blows +y toward the top-left
        else:
            fanbox.append(((-84, -76, -30, -12), (-1.0, -0.6)))  # bottom-left: blows into the lower-left corner
    # D2Q9
    cxs = np.array([0, 1, 0, -1, 0, 1, -1, -1, 1]); cys = np.array([0, 0, 1, 0, -1, 1, 1, -1, -1])
    w9 = np.array([4 / 9] + [1 / 9] * 4 + [1 / 36] * 4); opp = [0, 3, 4, 1, 2, 7, 8, 5, 6]
    tau = 0.6
    f = np.ones((9, nx, ny)) * w9[:, None, None]
    T = np.zeros((nx, ny))
    force = np.zeros((2, nx, ny))
    for (x0, x1, y0, y1), (fx, fy) in fanbox:
        m = (XX >= x0) & (XX <= x1) & (YY >= y0) & (YY <= y1) & ~solid
        n = math.hypot(fx, fy)
        force[0][m] = 2.0e-5 * fx / n; force[1][m] = 2.0e-5 * fy / n
    for it in range(steps):
        rho = f.sum(0)
        ux = (f * cxs[:, None, None]).sum(0) / rho + force[0] * tau / rho
        uy = (f * cys[:, None, None]).sum(0) / rho + force[1] * tau / rho
        ux[porous] *= 0.85; uy[porous] *= 0.85
        usq = ux * ux + uy * uy
        for i in range(9):
            cu = 3 * (cxs[i] * ux + cys[i] * uy)
            feq = rho * w9[i] * (1 + cu + 0.5 * cu * cu - 1.5 * usq)
            f[i] += -(f[i] - feq) / tau
        for i in range(9):
            f[i] = np.roll(np.roll(f[i], cxs[i], 0), cys[i], 1)
        # bounce-back walls
        fs = f[:, solid]
        f[:, solid] = fs[opp]
        # outside the case = open air at rest (pressure 1)
        for i in range(9):
            f[i][outside] = w9[i]
        # temperature: advect + diffuse, heat in the fins, ambient outside
        if it % 2 == 0:
            Tx = T - 0.5 * (ux * (np.roll(T, -1, 0) - np.roll(T, 1, 0)) + uy * (np.roll(T, -1, 1) - np.roll(T, 1, 1))) / 1.0 * 10
            lap = np.roll(T, 1, 0) + np.roll(T, -1, 0) + np.roll(T, 1, 1) + np.roll(T, -1, 1) - 4 * T
            T = np.clip(Tx + 0.12 * lap + 0.02 * heat, 0, 1)
            T[solid] = 0.0; T[outside] = 0.0
    speed = np.hypot(ux, uy); speed[solid] = 0
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    fig, ax = plt.subplots(1, 2, figsize=(16, 4.4), dpi=130, facecolor="#141517")
    for a_, field, cmap, ttl in ((ax[0], speed, "viridis", "air speed + streamlines"), (ax[1], T, "inferno", "air temperature (fins = heat)")):
        a_.set_facecolor("#141517")
        img = np.ma.masked_where(solid, field)
        a_.imshow(img.T, origin="lower", extent=[-98, 98, -43, 43], cmap=cmap, vmin=0, vmax=np.percentile(field[~solid], 99) or 1)
        a_.imshow(np.ma.masked_where(~solid, np.ones_like(field)).T, origin="lower", extent=[-98, 98, -43, 43], cmap="Greys", vmin=0, vmax=3, alpha=0.9)
        if field is speed:
            a_.streamplot(X, Y, ux.T, uy.T, density=1.6, color="white", linewidth=0.5, arrowsize=0.6)
        a_.set_title(f"{key}: {ttl}", color="#d8d6d0", fontsize=10)
        a_.tick_params(colors="#8d8a83", labelsize=7)
    fig.suptitle(sc["title"][:150], color="#d8d6d0", fontsize=9)
    fig.tight_layout()
    fig.savefig(out_png, facecolor="#141517")
    plt.close(fig)
    return out_png


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--no-flow", action="store_true")
    ap.add_argument("--power", type=float, default=CHIP["power"])
    a = ap.parse_args()
    keys = [k for k in SCEN if not a.only or k in a.only.split(",")]
    od = os.path.join(ROOT, "render", "airsim")
    os.makedirs(od, exist_ok=True)
    res = {}
    print(f"chip {a.power} W sustained, ambient {T_AMB} C, throttle at {CHIP_LIMIT} C   (estimates from typical part data)")
    print(f"{'':3s}{'fan':5s} {'flow L/s':>9s} {'CFM':>6s} {'Pa':>6s} {'in mm2':>7s} {'out mm2':>8s} {'exit m/s':>8s} | chip C  max W")
    for k in keys:
        sc = dict(SCEN[k]); sc["power"] = a.power
        r = run_network(sc)
        res[k] = r
        first = True
        for fid, f in r["fans"].items():
            tail = f"| {r['t_chip']:6.1f}  {r['max_power']:4.1f}" if first else "|"
            print(f"{k if first else '':3s}{fid:5s} {f['q_ls']:9.3f} {f['q_cfm']:6.3f} {f['dp']:6.1f} {f['a_in']:7.1f} {f['a_out']:8.1f} {f['v_out']:8.2f} {tail}")
            first = False
        if not a.no_flow:
            png = flow_picture(k, SCEN[k], os.path.join(od, f"airsim_{k}.png"))
            if png:
                print(f"     flow picture: {png}")
    json.dump({k: dict(title=SCEN[k]["title"], **v) for k, v in res.items()}, open(os.path.join(od, "airsim_results.json"), "w"), indent=1)
    print("legend:")
    for k in keys:
        print(f"  {SCEN[k]['title']}")


if __name__ == "__main__":
    main()
