#!/usr/bin/env python3
"""Renders the VRTX calibration macros with a made-up printer state and checks the G-code
that comes out. No Klipper needed, only Jinja2.

    tests/render_check.py

Klipper builds a macro with Jinja2 and the delimiters {% %} and { }. This does the same with
a stand-in for the `printer` object (three tools, a Nudge probe, a Voron-sized bed) and
prints the lines a macro would run. It checks the Nudge clear height, the error watchdog,
the return move and the two endings of VRTX_CALIBRATE (park_after_calibrate 0 and 1). It also
checks the order of the dock moves (z_hop above 0: hop, sideways, Z, no hop on the way back; z_hop 0: lift to safe_z first).
It cannot check what the lines do on a real printer.
"""
import os
import re
import sys

import jinja2

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(REPO, "vrtx.cfg")
DOCK = os.path.join(REPO, "vrtx_dock.cfg")
TOOLS_CORE = os.path.join(REPO, "vrtx_tools_core.cfg")


class D(dict):
    """dict with attribute access, like the objects Klipper hands to a template."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key, value):
        self[key] = value


def d(**kw):
    return D(kw)


def load_macros(path):
    text = open(path).read()
    macros = {}
    sections = re.split(r"(?m)^\[", text)
    for sec in sections[1:]:
        head, _, body = sec.partition("]\n")
        kind, _, name = head.partition(" ")
        if kind not in ("gcode_macro", "delayed_gcode"):
            continue
        m = re.search(r"(?m)^gcode:\s*\n((?:[ \t]+.*\n|[ \t]*\n)*)", body)
        lines = []
        if m:
            for line in m.group(1).split("\n"):
                if line.strip().startswith("#"):
                    continue  # configparser drops comment lines
                lines.append(line.split("#")[0])  # Klipper cuts a line at the hash sign, also inside quotes
        macros[name.strip()] = "\n".join(lines)
    return macros


MACROS = load_macros(CORE)
MACROS.update(load_macros(DOCK))
MACROS.update(load_macros(TOOLS_CORE))


class Raise(Exception):
    pass


def make_env(echo):
    env = jinja2.Environment("{%", "%}", "{", "}")

    def respond(msg):
        echo.append(msg)
        return ""

    def raise_error(msg):
        raise Raise(msg)

    env.globals["action_respond_info"] = respond
    env.globals["action_raise_error"] = raise_error
    return env


def printer_state(**over):
    """A hotend swapper with T0, T1, T2, the Nudge at X97.5 Y321.5 Z53, safe_z 30."""
    settings = d(
        reference_tool=0, offset_method="tool_parameter", calibration="nudge",
        nudge_x=97.5, nudge_y=321.5, nudge_z=53.0, z_source="nudge",
        z_switch_x="unset", z_switch_y="unset", safe_z=30.0, travel_speed=200.0,
        z_speed=20.0, cal_temp=0.0, max_offset=10.0, nudge_margin=1.0,
        nudge_clear_z=10.0, park_after_calibrate=0,
    )
    tools = {"tool T%d" % n: d(gcode_x_offset=0.0, gcode_y_offset=0.0, gcode_z_offset=0.0, heater="")
             for n in range(3)}
    p = d(
        toolhead=d(position=d(x=120.0, y=200.0, z=75.0), homed_axes="xyz",
                   axis_minimum=d(x=0.0, y=0.0, z=-5.0), axis_maximum=d(x=350.0, y=350.0, z=340.0)),
        gcode_move=d(gcode_position=d(x=120.0, y=200.0, z=75.0)),
        toolchanger=d(tool_number=0, tool_numbers=[0, 1, 2], tool_names=["tool T0", "tool T1", "tool T2"]),
        save_variables=d(variables=d()),
        configfile=d(settings=d(tools_calibrate=d(spread=4.0))),
        tools_calibrate=d(),
        print_stats=d(state="standby"),
        vrtx_z_probe=None,
    )
    p["gcode_macro _VRTX_SETTINGS"] = settings
    p["gcode_macro _VRTX_STATE"] = d(cal_armed=0)
    p["gcode_macro _VRTX_DOCK_STATE"] = d(force_printing=0)
    p.update(tools)
    for k, v in over.items():
        if k in settings or k.startswith("s_"):
            settings[k.replace("s_", "", 1) if k.startswith("s_") else k] = v
        else:
            p[k] = v
    return p


def render(name, printer, **params):
    echo = []
    env = make_env(echo)
    tpl = env.from_string(MACROS[name])
    out = tpl.render(printer=printer, params=d(**params), rawparams=" ".join("%s=%s" % kv for kv in params.items()))
    lines = [l.strip() for l in out.split("\n") if l.strip()]
    return lines, echo


FAILED = []


def check(label, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + label + ("" if cond else "   " + str(detail)))
    if not cond:
        FAILED.append(label)


def main():
    # --- _VRTX_NUDGE_CLEAR ------------------------------------------------------------
    lines, _ = render("_VRTX_NUDGE_CLEAR", printer_state())          # Z 75, clear 63
    check("clear: already above the clear height, no move", lines == [], lines)
    p = printer_state()
    p["gcode_move"].gcode_position.z = 49.3
    lines, _ = render("_VRTX_NUDGE_CLEAR", p)
    check("clear: at the pin it rises to nudge_z + 10 = 63 (not to safe_z 30)",
          lines == ["G90", "G1 Z63.0 F1200.0"], lines)
    p = printer_state(safe_z=100.0)
    p["gcode_move"].gcode_position.z = 49.3
    lines, _ = render("_VRTX_NUDGE_CLEAR", p)
    check("clear: a higher safe_z wins", lines == ["G90", "G1 Z100.0 F1200.0"], lines)
    p = printer_state()
    del p["gcode_macro _VRTX_SETTINGS"]["nudge_clear_z"]
    p["gcode_move"].gcode_position.z = 20.0
    lines, _ = render("_VRTX_NUDGE_CLEAR", p)
    check("clear: nudge_clear_z missing in an old config = 10 mm", lines == ["G90", "G1 Z63.0 F1200.0"], lines)

    # --- _VRTX_NUDGE_GOTO / _VRTX_NUDGE_LIFT --------------------------------------------
    p = printer_state()
    lines, _ = render("_VRTX_NUDGE_GOTO", p)
    i_clear = lines.index("_VRTX_NUDGE_CLEAR")
    i_xy = [i for i, l in enumerate(lines) if l.startswith("G1 X")][0]
    i_z = [i for i, l in enumerate(lines) if l.startswith("G1 Z")][0]
    check("goto: clear height first, then X/Y, then down to nudge_z", i_clear < i_xy < i_z, lines)
    check("goto: no _VRTX_SAFE_Z any more", "_VRTX_SAFE_Z" not in lines, lines)
    lines, _ = render("_VRTX_NUDGE_LIFT", p)
    check("lift: calls the clear height, no lift to safe_z", lines == ["_VRTX_NUDGE_CLEAR"], lines)

    # --- watchdog -------------------------------------------------------------------------
    # Klipper renders a delayed gcode when its timer fires (one second after the arming, while the
    # calibration runs), not when it runs. So the delayed gcode itself must hold no condition.
    lines, _ = render("_VRTX_CAL_WATCHDOG", printer_state())
    check("watchdog: the delayed gcode only calls the macro, whatever the state at render time",
          lines == ["_VRTX_CAL_WATCHDOG_RUN"], lines)
    p = printer_state()
    p["gcode_macro _VRTX_STATE"].cal_armed = 1
    p["gcode_move"].gcode_position.x = 22.0
    p["gcode_move"].gcode_position.y = 11.0
    lines, _ = render("_VRTX_CAL_WATCHDOG", p)
    check("watchdog: armed and far from the pin at render time still only calls the macro",
          lines == ["_VRTX_CAL_WATCHDOG_RUN"], lines)
    p = printer_state()
    lines, _ = render("_VRTX_CAL_WATCHDOG_RUN", p)
    check("watchdog: not armed, does nothing", lines == [], lines)
    for label, x, y, expect in (("near the pin", 98.0, 322.0, True), ("at the docks", 22.0, 11.0, False)):
        p = printer_state()
        p["gcode_macro _VRTX_STATE"].cal_armed = 1
        p["gcode_move"].gcode_position.x = x
        p["gcode_move"].gcode_position.y = y
        lines, _ = render("_VRTX_CAL_WATCHDOG_RUN", p)
        lifted = "_VRTX_NUDGE_CLEAR" in lines
        check("watchdog: armed, %s -> %s" % (label, "raises" if expect else "leaves it"), lifted == expect, lines)
        check("watchdog: armed, %s -> disarms itself" % label, any("cal_armed VALUE=0" in l for l in lines), lines)

    # --- return move --------------------------------------------------------------------
    lines, _ = render("_VRTX_CAL_RETURN", printer_state(), X=120.0, Y=200.0, Z=75.0)
    check("return: clear height, then X/Y, then Z",
          lines[0] == "_VRTX_NUDGE_CLEAR" and lines[2].startswith("G1 X120.0 Y200.0")
          and lines[3].startswith("G1 Z75.0"), lines)
    lines, echo = render("_VRTX_CAL_RETURN", printer_state(), X=98.0, Y=322.0, Z=60.0)
    check("return: start over the pin below the clear height -> skipped with a warning",
          not any(l.startswith("G1") for l in lines) and any("_VRTX_ECHO" in l for l in lines), lines)
    lines, _ = render("_VRTX_CAL_RETURN", printer_state(), X=98.0, Y=322.0, Z=80.0)
    check("return: start over the pin but above the clear height -> goes back",
          any(l.startswith("G1 X98.0 Y322.0") for l in lines), lines)

    # --- VRTX_CALIBRATE --------------------------------------------------------------------
    for park in (0, 1):
        p = printer_state(park_after_calibrate=park)
        lines, _ = render("VRTX_CALIBRATE", p, SAVE=0)
        print("\n  VRTX_CALIBRATE, park_after_calibrate: %d" % park)
        for l in lines:
            print("     " + l)
        print()
        names = [l.split()[0] for l in lines]
        measures = [l for l in lines if l.startswith("_VRTX_MEASURE")]
        check("calibrate park=%d: measures T0 (reference), T1, T2" % park, len(measures) == 3, measures)
        check("calibrate park=%d: watchdog armed once and disarmed once" % park,
              names.count("_VRTX_CAL_ARM") == 1 and names.count("_VRTX_CAL_DISARM") == 1, lines)
        check("calibrate park=%d: armed before the first measurement, disarmed after the last" % park,
              names.index("_VRTX_CAL_ARM") < names.index("_VRTX_MEASURE")
              and names.index("_VRTX_CAL_DISARM") > len(names) - 1 - names[::-1].index("_VRTX_MEASURE"), lines)
        if park == 1:
            check("calibrate park=1: UNSELECT_TOOL after the disarm",
                  "UNSELECT_TOOL" in lines and lines.index("UNSELECT_TOOL") > names.index("_VRTX_CAL_DISARM"), lines)
            check("calibrate park=1: no swap back to the starting tool",
                  not any(l.startswith("_VRTX_SELECT") for l in lines), lines)
            check("calibrate park=1: offsets cleared, then the return to the start position",
                  "SET_GCODE_OFFSET X=0 Y=0 Z=0" in lines
                  and lines[-2].startswith("_VRTX_CAL_RETURN X=120.0 Y=200.0 Z=75.0"), lines)
        else:
            check("calibrate park=0: old ending, the starting tool is mounted again",
                  "_VRTX_SELECT T=0" in lines and "UNSELECT_TOOL" not in lines, lines)

    # a tool whose dock is not taught is left out, the run goes on
    p = printer_state(s_park_after_calibrate=1)
    p["toolchanger"].tool_numbers = [0, 1, 2, 3]
    p["toolchanger"].tool_names = ["tool T%d" % n for n in range(4)]
    p["tool T3"] = d(gcode_x_offset=0.0, gcode_y_offset=0.0, gcode_z_offset=0.0, heater="")
    for n in range(4):
        p["gcode_macro _VRTX_DOCK_T%d" % n] = d(taught=0 if n == 3 else 1)
    lines, _ = render("VRTX_CALIBRATE", p, SAVE=0)
    measured = [l.split()[1] for l in lines if l.startswith("_VRTX_MEASURE")]
    check("calibrate: untaught dock T3 is skipped with a message, T0 T1 T2 still measured",
          measured == ["T=0", "T=1", "T=2"] and any("T3 skipped" in l for l in lines), lines)
    check("calibrate: skipping a tool does not skip the park ending",
          "UNSELECT_TOOL" in lines and lines[-2].startswith("_VRTX_CAL_RETURN"), lines)
    lines, _ = render("VRTX_CALIBRATE", p, SAVE=0, TOOL=3)
    check("calibrate TOOL=3 (untaught) is still measured, so the dock error stays visible",
          any(l.startswith("_VRTX_MEASURE T=3") for l in lines), lines)

    # refusals
    p = printer_state(nudge_clear_z=400.0)
    lines, _ = render("VRTX_CALIBRATE", p, SAVE=0)
    check("calibrate: nudge_clear_z too big -> refuses, moves nothing",
          any("Nothing was done" in l for l in lines) and not any(l.startswith("_VRTX_MEASURE") for l in lines), lines)
    p = printer_state(nudge_z="unset")
    lines, _ = render("VRTX_CALIBRATE", p, SAVE=0)
    check("calibrate: nudge not set -> refuses (and the new check does not choke on 'unset')",
          any("not set" in l for l in lines), lines)
    p = printer_state()
    p["toolhead"].homed_axes = "xy"
    lines, _ = render("VRTX_CALIBRATE", p, SAVE=0)
    check("calibrate: not homed -> refuses, no arming",
          any("Home all axes" in l for l in lines) and "_VRTX_CAL_ARM" not in lines, lines)

    # --- dock move order: z_hop ---------------------------------------------------------------
    def dock_state(z_hop=None, z_mode="absolute", z=20.0, failed=0):
        settings = d(safe_z=40.0, z_mode=z_mode, lift_min=0, travel_speed=200.0, z_speed=20.0,
                     approach_speed=40.0, engage_speed=8.0, pullout_speed=8.0, travel_accel="fast",
                     accel_fast=0, accel_slow=0, lane_guard=0, approach="0,-25,0/0,-5,0",
                     pickup_in="", dropoff_in="", pickup_out="", dropoff_out="", seat_dwell=300,
                     check_switches=0, restore_move=1)
        if z_hop is not None:
            settings["z_hop"] = z_hop
        pr = printer_state()
        pr["toolhead"].position = d(x=150.0, y=200.0, z=z)
        pr["toolhead"].max_accel = 3000
        pr["gcode_macro _VRTX_DOCK_SETTINGS"] = settings
        pr["gcode_macro _VRTX_DOCK_STATE"] = d(force_printing=0, failed=failed, check_problems=0,
                                               accel_saved=0, print_accel=0.0)
        pr["gcode_macro _VRTX_DOCK_T0"] = d(taught=1, park_x=5.0, park_y=60.0, park_z=300.0,
                                            approach="", pickup_in="", dropoff_in="",
                                            pickup_out="", dropoff_out="")
        return pr

    def notes(lines):
        return [re.search(r"NOTE=(\S+)", l).group(1) for l in lines if l.startswith("_VRTX_DOCK_GO")]

    def zvalue(line):
        return float(re.search(r" Z=(\S+)", line).group(1))

    # default (z_hop missing, as in an old config, or 0): the lift to safe_z comes first
    for label, hop in (("missing (old config)", None), ("0", 0)):
        p = dock_state(z_hop=hop)
        begin, _ = render("_VRTX_DOCK_BEGIN", p)
        walk, _ = render("_VRTX_DOCK_WALK", p, T=0, MODE="pickup_in")
        check("z_hop %s: lift to safe_z first, then sideways, then Z" % label,
              notes(begin + walk)[:3] == ["up_to_safe_z", "to_first_pickup_in_step", "down_to_first_pickup_in_step"],
              notes(begin + walk))
        end, _ = render("_VRTX_DOCK_END", p)
        check("z_hop %s: the lift at the end is still there" % label, notes(end) == ["up_to_safe_z"], end)

    # z_hop 10: hop, sideways (X and Y together), Z, then the path
    p = dock_state(z_hop=10, z=20.0)
    begin, _ = render("_VRTX_DOCK_BEGIN", p)
    walk, _ = render("_VRTX_DOCK_WALK", p, T=0, MODE="pickup_in")
    seq = notes(begin + walk)
    check("z_hop 10: hop, then sideways, then Z, then the path",
          seq[:4] == ["z_hop", "to_first_pickup_in_step", "down_to_first_pickup_in_step", "pickup_in_step_2"], seq)
    hop_line = [l for l in begin if "NOTE=z_hop" in l][0]
    check("z_hop 10: the hop is 10 mm above the Z the carriage is at (20 -> 30), not safe_z",
          zvalue(hop_line) == 30.0 and " X=" not in hop_line and " Y=" not in hop_line, hop_line)
    first = [l for l in walk if "to_first_pickup_in_step" in l][0]
    zmove = [l for l in walk if "down_to_first_pickup_in_step" in l][0]
    check("z_hop 10: the sideways move is X and Y together without Z, the Z move has no X or Y",
          " X=" in first and " Y=" in first and " Z=" not in first and " X=" not in zmove and " Y=" not in zmove,
          (first, zmove))
    # a carriage at or above safe_z is already clear: no hop (the docks of the real machine: safe_z 300)
    for z, sz in ((300.0, 300.0), (335.0, 300.0), (40.0, 40.0)):
        p = dock_state(z_hop=10, z=z)
        p["gcode_macro _VRTX_DOCK_SETTINGS"].safe_z = sz
        begin, _ = render("_VRTX_DOCK_BEGIN", p)
        check("z_hop 10 at Z %.0f with safe_z %.0f: no hop, the carriage is already clear" % (z, sz),
              notes(begin) == [], begin)
    p = dock_state(z_hop=10, z=295.0)
    p["gcode_macro _VRTX_DOCK_SETTINGS"].safe_z = 300.0
    begin, _ = render("_VRTX_DOCK_BEGIN", p)
    check("z_hop 10 at Z 295 with safe_z 300: still hops (to 305)",
          notes(begin) == ["z_hop"] and zvalue(begin[-1]) == 305.0, begin)
    p = dock_state(z_hop=10, z=325.0)
    p["gcode_macro _VRTX_DOCK_SETTINGS"].safe_z = 330.0
    p["toolhead"].axis_maximum.z = 328.0
    begin, _ = render("_VRTX_DOCK_BEGIN", p)
    check("z_hop 10 below a high safe_z: the hop stops at the axis maximum (328)",
          notes(begin) == ["z_hop"] and zvalue(begin[-1]) == 328.0, begin)
    for z in (20.0, 300.0):
        p = dock_state(z_hop=10, z=z)
        end, _ = render("_VRTX_DOCK_END", p)
        check("z_hop 10, Z %.0f: no hop and no lift at the end, the way back is not preceded by a Z move" % z,
              notes(end) == [], end)
    p = dock_state(z_hop=10, z=300.0)
    restore, _ = render("_VRTX_DOCK_RESTORE", p, RX=120.0, RY=200.0, RZ=20.0)
    check("z_hop 10: the way back is sideways, then Z",
          notes(restore) == ["back_to_print_xy", "back_to_print_z"], restore)
    end, _ = render("_VRTX_DOCK_END", dock_state(z_hop=10, z=20.0, failed=1))
    check("z_hop 10: after a failed check the slow lift to safe_z stays", notes(end) == ["up_to_safe_z"], end)
    begin, _ = render("_VRTX_DOCK_BEGIN", dock_state(z_hop=10), DRY=1)
    end, _ = render("_VRTX_DOCK_END", dock_state(z_hop=10), DRY=1)
    check("z_hop 10: a dry run shows the hop at the start, nothing at the end",
          notes(begin) == ["z_hop"] and notes(end) == [], (begin, end))

    # keep and lift do not use the hop, and are not refused for a z_hop that stays in the file
    for zm in ("keep", "lift"):
        p = dock_state(z_hop=10, z_mode=zm)
        try:
            render("_VRTX_DOCK_VALIDATE", p, T=0)
            ok = True
        except Raise as e:
            ok = False
        check("z_hop 10 with z_mode %s: the check passes (the setting is just not used)" % zm, ok)
        begin, _ = render("_VRTX_DOCK_BEGIN", p)
        check("z_hop 10 with z_mode %s: the hop is not used" % zm, "z_hop" not in notes(begin), begin)
    p = dock_state(z_hop=10)
    try:
        render("_VRTX_DOCK_VALIDATE", p, T=0)
        check("z_hop 10 with z_mode absolute passes the check", True)
    except Raise as e:
        check("z_hop 10 with z_mode absolute passes the check", False, e)
    p = dock_state(z_hop=-5)
    try:
        render("_VRTX_DOCK_VALIDATE", p, T=0)
        ok = False
    except Raise as e:
        ok = "z_hop must be" in str(e)
    check("a negative z_hop is refused by the check", ok)

    # --- the hook after a tool change: VRTX_USER_AFTER_T ----------------------------------------
    def t_done_state(failed=0, status="ready", tool=1):
        pr = printer_state()
        pr["toolchanger"].status = status
        pr["toolchanger"].tool_number = tool
        pr["gcode_macro _VRTX_DOCK_STATE"] = d(force_printing=0, failed=failed, in_t=1)
        pr["gcode_macro _VRTX_TOOLS_STATE"] = d(change_paused=0, change_z=20.0, direct=0)
        return pr

    lines, _ = render("_VRTX_T_DONE", t_done_state(), T=1)
    check("T done: the user hook runs after the change, once, with the new tool",
          lines.count("VRTX_USER_AFTER_T T=1") == 1 and lines.index("VRTX_USER_AFTER_T T=1") > lines.index("_VRTX_LOG_END T=1"),
          lines)
    lines, _ = render("_VRTX_T_DONE", t_done_state(failed=1), T=1)
    check("T done: no user hook after a failed change", "VRTX_USER_AFTER_T T=1" not in lines, lines)
    lines, _ = render("_VRTX_T_DONE", t_done_state(status="error"), T=1)
    check("T done: no user hook when the changer did not finish", not any(l.startswith("VRTX_USER_AFTER_T") for l in lines), lines)
    lines, _ = render("VRTX_USER_AFTER_T", printer_state(), T=2)
    check("the user hook is empty by default", lines == [], lines)

    # --- VRTX_DROP_TOOL ----------------------------------------------------------------------
    def back_state(tool=2, status="ready", printing="standby", homed="xyz"):
        pr = printer_state()
        pr["toolchanger"].status = status
        pr["toolchanger"].tool_number = tool
        pr["print_stats"] = d(state=printing)
        pr["toolhead"].homed_axes = homed
        return pr

    lines, echo = render("VRTX_DROP_TOOL", back_state())
    check("put back: UNSELECT_TOOL for the mounted tool", lines == ["UNSELECT_TOOL"] and any("T2" in e for e in echo), (lines, echo))
    lines, echo = render("VRTX_DROP_TOOL", back_state(tool=-1))
    check("put back: an empty carriage does nothing", lines == [] and any("empty" in e for e in echo), (lines, echo))
    for st in ("printing", "paused"):
        try:
            render("VRTX_DROP_TOOL", back_state(printing=st)); ok = False
        except Raise:
            ok = True
        check("put back: refused while a print is %s" % st, ok)
    lines, _ = render("VRTX_DROP_TOOL", back_state(printing="printing"), FORCE=1)
    check("put back: FORCE=1 overrides the print check", lines == ["UNSELECT_TOOL"], lines)
    for label, kw in (("not homed", dict(homed="")), ("changer not ready", dict(status="changing"))):
        try:
            render("VRTX_DROP_TOOL", back_state(**kw)); ok = False
        except Raise:
            ok = True
        check("put back: refused when %s" % label, ok)

    # --- VRTX_LOAD_FILAMENT / VRTX_UNLOAD_FILAMENT ----------------------------------------------
    def fil_state(tool=2, status="ready", printing="standby", homed="xyz", ftemp=None, can_extrude=True):
        pr = back_state(tool=tool, status=status, printing=printing, homed=homed)
        pr["gcode_macro _VRTX_TOOLS_SETTINGS"] = d(
            load_temp=210.0, load_length=40.0, load_speed=5.0, purge_length=50.0, purge_speed=3.0,
            unload_push=10.0, unload_length=60.0, unload_speed=10.0)
        pr["toolhead"].extruder = "extruder"
        pr["extruder"] = d(can_extrude=can_extrude)
        if ftemp is not None:
            pr["save_variables"] = d(variables={"t2_filament": {"temp": ftemp}})
        return pr

    lines, _ = render("VRTX_LOAD_FILAMENT", fil_state(), T=2)
    check("load: mount, heat and wait at load_temp, move, finish",
          lines[0] == "_VRTX_FILAMENT_MOUNT T=2" and lines[1] == "VRTX_SET_TEMP T=2 TARGET=210.0 WAIT=1"
          and lines[2].startswith("_VRTX_FILAMENT_MOVE T=2 PUSH=40.0 SPEED=5.0 PUSH2=50.0 SPEED2=3.0")
          and lines[3].startswith("_VRTX_FILAMENT_FINISH T=2 HOT=0 DROP=0 WHAT=load"), lines)
    lines, _ = render("VRTX_LOAD_FILAMENT", fil_state(ftemp=245.0), T=2)
    check("load: the filament temperature of the tool wins over load_temp", "TARGET=245.0" in lines[1], lines)
    lines, _ = render("VRTX_LOAD_FILAMENT", fil_state(ftemp=245.0), T=2, TEMP=190)
    check("load: TEMP= wins over everything", "TARGET=190.0" in lines[1], lines)
    for label, kw, extra in (("a print is running", dict(printing="printing"), {}),
                             ("the changer is busy", dict(status="changing"), {}),
                             ("TEMP is too low", {}, dict(TEMP=100)),
                             ("no tool given and none mounted", dict(tool=-1), {}),
                             ("another tool is needed and not homed", dict(homed="", tool=1), {})):
        try:
            render("VRTX_LOAD_FILAMENT", fil_state(**kw), **(dict(T=2) if "no tool" not in label else {}), **extra); ok = False
        except Raise:
            ok = True
        check("load: refused when %s" % label, ok)
    lines, _ = render("VRTX_LOAD_FILAMENT", fil_state(tool=2, homed=""), T=2)
    check("load: the tool is already mounted, homing is not needed", lines != [], lines)

    lines, _ = render("VRTX_UNLOAD_FILAMENT", fil_state(), T=2)
    check("unload: push, pull, put the tool back by default",
          lines[2].startswith("_VRTX_FILAMENT_MOVE T=2 PUSH=10.0 SPEED=3.0 PULL=60.0 SPEED2=10.0")
          and "DROP=1" in lines[3] and "WHAT=unload" in lines[3], lines)
    lines, _ = render("VRTX_UNLOAD_FILAMENT", fil_state(printing="paused"), T=2) if False else (None, None)
    try:
        render("VRTX_UNLOAD_FILAMENT", fil_state(printing="paused"), T=2); ok = False
    except Raise:
        ok = True
    check("unload: refused while a print is paused", ok)

    def moves(**kw):
        pr = fil_state(**kw.pop("st", {}))
        lines, _ = render("_VRTX_FILAMENT_MOVE", pr, T=2, **kw)
        return [l for l in lines if l.startswith("G1")], lines
    g, lines = moves(PUSH=40, SPEED=5, PUSH2=50, SPEED2=3)
    check("moves: 40 mm in one step at F300, 50 mm in two steps of 25 at F180",
          g == ["G1 E40.000 F300", "G1 E25.000 F180", "G1 E25.000 F180"] and "M83" in lines and "M400" in lines, lines)
    g, _ = moves(PULL=60, SPEED2=10)
    check("moves: 60 mm back in two steps of 30 at F600", g == ["G1 E-30.000 F600", "G1 E-30.000 F600"], g)
    check("moves: the largest step is at most 40 mm", all(float(x.split()[1][1:].lstrip("-")) <= 40 for x in moves(PUSH=170, SPEED=5)[0]))
    try:
        moves(PUSH=10, SPEED=5, st=dict(can_extrude=False)); ok = False
    except Raise:
        ok = True
    check("moves: a cold nozzle stops before anything moves", ok)
    _, lines = moves(PUSH=10, SPEED=5)
    check("moves: a pending retract is forgotten", any("t2_retracted VALUE=0.0" in l for l in lines), lines)

    lines, _ = render("_VRTX_FILAMENT_FINISH", fil_state(), T=2, HOT=0, DROP=1, WHAT="unload")
    check("finish: heater off, tool back", lines[0] == "VRTX_SET_TEMP T=2 TARGET=0" and "VRTX_DROP_TOOL" in lines, lines)
    lines, _ = render("_VRTX_FILAMENT_FINISH", fil_state(), T=2, HOT=1, DROP=0, WHAT="load")
    check("finish: HOT=1 keeps the heater on", not any("TARGET=0" in l for l in lines), lines)

    # --- tool change log and statistics ---------------------------------------------------------
    import ast

    def apply(pr, lines):
        """Runs SET_GCODE_VARIABLE, SAVE_VARIABLE and the nested _VRTX_LOG_ macros like Klipper does."""
        for line in lines:
            m = re.match(r'SET_GCODE_VARIABLE MACRO=(\S+) VARIABLE=(\S+) VALUE="?(.*?)"?$', line)
            if m:
                pr["gcode_macro " + m.group(1)][m.group(2)] = ast.literal_eval(m.group(3))
                continue
            m = re.match(r'SAVE_VARIABLE VARIABLE=(\S+) VALUE="?(.*?)"?$', line)
            if m:
                pr["save_variables"].variables[m.group(1)] = ast.literal_eval(m.group(2))
                continue
            if line.startswith("_VRTX_LOG_"):
                name, *args = line.split()
                run(pr, name, **dict(a.split("=", 1) for a in args))

    def run(pr, macro, **params):
        lines, _ = render(macro, pr, **params)
        apply(pr, lines)
        return lines

    def log_state(**ps):
        pr = printer_state()
        pr["gcode_macro _VRTX_LOG"] = d(entries=[], pending={}, job={})
        pr["toolhead"].estimated_print_time = 100.0
        pr["print_stats"] = D(dict(dict(state="printing", filename="a;b's.gcode", print_duration=50.0), **ps))
        return pr

    def change(pr, frm, to, sec):
        run(pr, "_VRTX_LOG_BEGIN", T=to, FROM=frm)
        pr["toolhead"].estimated_print_time += sec
        pr["toolchanger"].tool_number = to
        run(pr, "_VRTX_LOG_END", T=to)

    def stats_of(pr):
        return pr["save_variables"].variables.get("vrtx_stats", {})

    p = log_state()
    change(p, 0, 1, 10.0)
    change(p, 1, 2, 12.0)
    change(p, 2, 1, 14.0)
    s = stats_of(p)
    check("stats: changes and seconds are kept per tool", s["t1"] == {"n": 2, "s": 24.0, "fp": 0, "fd": 0}
          and s["t2"]["n"] == 1 and "t0" not in s, s)
    lg = p["gcode_macro _VRTX_LOG"]
    check("stats: the print is counted too", (lg.job["n"], lg.job["s"], lg.job["f"]) == (3, 36.0, 0), lg.job)
    run(p, "_VRTX_LOG_BEGIN", T=2, FROM=1)
    run(p, "_VRTX_LOG_FAIL", T=1, DROP=1)
    run(p, "_VRTX_LOG_FAIL")
    s = stats_of(p)
    check("stats: a failure while putting T1 back is T1's, and is counted once",
          s["t1"]["fd"] == 1 and s["t2"] == {"n": 1, "s": 12.0, "fp": 0, "fd": 0} and lg.job["f"] == 1, s)
    run(p, "_VRTX_LOG_BEGIN", T=2, FROM=1)
    run(p, "_VRTX_LOG_BEGIN", T=2, FROM=1)
    check("stats: a change left over by an error is counted at the next one", stats_of(p)["t2"]["fp"] == 1, stats_of(p))
    run(p, "_VRTX_LOG_FAIL")
    p["print_stats"].print_duration = 5.0
    change(p, 1, 0, 8.0)
    check("stats: the same file from the start again is a new print",
          (lg.job["n"], lg.job["f"]) == (1, 0) and stats_of(p)["t2"]["fp"] == 2, lg.job)
    p["print_stats"].state = "standby"
    change(p, 0, 1, 8.0)
    check("stats: a change outside a print is not added to the print", lg.job["n"] == 1 and stats_of(p)["t1"]["n"] == 3, lg.job)
    check("stats: the list keeps the last 20", len([change(p, 0, 1, 1.0) for _ in range(25)]) == 25 and len(lg.entries) == 20)
    lines = run(p, "VRTX_TOOL_STATS")
    check("stats: one line per tool, the total and the print", sum("changes" in l for l in lines) == 5, lines)
    run(p, "VRTX_TOOL_STATS", RESET=1, T=1)
    check("stats: RESET=1 T=1 clears only T1", "t1" not in stats_of(p) and "t2" in stats_of(p), stats_of(p))
    run(p, "VRTX_TOOL_LOG", RESET=1)
    check("stats: clearing the list keeps the statistics", lg.entries == [] and "t2" in stats_of(p))
    run(p, "VRTX_TOOL_STATS", RESET=1, SINCE="2026-12-17")
    check("stats: RESET=1 clears everything and keeps the date", stats_of(p) == {"since": "2026-12-17"} and lg.job == {}, stats_of(p))
    check("stats: an empty table prints", run(p, "VRTX_TOOL_STATS") != [])

    # --- reading the switches: no wait when they are right -------------------------------------
    def looks(when, dock, head, settle=300):
        pr = printer_state()
        pr["gcode_macro _VRTX_DOCK_SETTINGS"] = d(switch_settle=settle)
        if dock: pr["gcode_button vrtx_dock_t1"] = d(state=dock)
        if head: pr["gcode_button vrtx_head"] = d(state=head)
        calls, _ = render("_VRTX_DOCK_SETTLE", pr, T=1, WHEN=when)
        out = []
        for c in calls:
            out += render("_VRTX_DOCK_LOOK", pr, **dict(a.split("=") for a in c.split()[1:]))[0]
        return out
    check("switches: right after a pickup, nothing waits", looks("after_pickup", "RELEASED", "PRESSED") == [])
    check("switches: right after a drop-off, nothing waits", looks("after_dropoff", "PRESSED", "RELEASED") == [])
    check("switches: no switches, nothing waits", looks("after_pickup", None, None) == [])
    check("switches: a wrong one waits switch_settle in all, and M400 follows every G4",
          looks("after_pickup", "PRESSED", "PRESSED") == ["G4 P60", "M400"] * 5, looks("after_pickup", "PRESSED", "PRESSED"))
    check("switches: during the pickup only the carriage switch counts", looks("during_pickup", "PRESSED", "PRESSED") == [])
    check("switches: switch_settle 0 never waits", looks("after_pickup", "PRESSED", "RELEASED", 0) == [])

    # --- VRTX_RESUME: straight to the new place --------------------------------------------------
    def resume_state(direct=1, setting=True, z=200.0):
        pr = printer_state()
        pr["pause_resume"] = d(is_paused=True)
        pr["gcode_macro _VRTX_TOOLS_SETTINGS"] = d(resume_direct=setting)
        pr["gcode_macro _VRTX_TOOLS_STATE"] = d(change_paused=0, change_z=120.0, direct=direct)
        pr["toolhead"].position.z = z
        return pr
    lines, _ = render("_VRTX_RESUME_FINISH", resume_state(), T=1, RESUME=1)
    check("resume_direct: after the prime, before RESUME",
          lines.index("VRTX_PRIME T=1 AUTO=1 FORCE=1") < lines.index("_VRTX_RESUME_HERE") < lines.index("RESUME"), lines)
    for label, st in (("the setting is off", resume_state(setting=False)), ("the pause was not from the change", resume_state(direct=0))):
        lines, _ = render("_VRTX_RESUME_FINISH", st, T=1, RESUME=1)
        check("resume_direct: not when " + label, "_VRTX_RESUME_HERE" not in lines and "RESUME" in lines, lines)
    lines, _ = render("_VRTX_RESUME_HERE", resume_state(z=200.0))
    check("resume_direct: high enough, no move", lines == ["RESTORE_GCODE_STATE NAME=PAUSE_STATE MOVE=0", "SAVE_GCODE_STATE NAME=PAUSE_STATE"], lines)
    lines, _ = render("_VRTX_RESUME_HERE", resume_state(z=30.0))
    check("resume_direct: too low (at a brush), up to 5 mm above the print first", lines[:2] == ["G90", "G1 Z125.0 F1200.0"], lines)
    p = t_done_state(failed=1)
    lines, _ = render("_VRTX_T_DONE", p, T=1)
    check("resume_direct: a failed change allows it", any("direct VALUE=1" in l for l in lines), lines)
    p["gcode_macro _VRTX_TOOLS_STATE"].change_paused = 1
    lines, _ = render("_VRTX_T_DONE", p, T=1)
    check("resume_direct: not when the print was paused already (M600, by hand)", not any("direct VALUE" in l for l in lines), lines)

    print()
    if FAILED:
        print("%d check(s) failed" % len(FAILED))
        sys.exit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
