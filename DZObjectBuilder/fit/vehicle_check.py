# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Check a car or motorbike before it is built (DMT model_check: check_vehicle / check_moto): what the fit finds in
the model (wheels, steering wheel or handlebar, seats, lights, doors, how the rider sits) as report lines, and the
found parts colored right on the model (the shared check preview of fit/model_check.py, removed by the clear button
of the Check panel and before every build).

check(context, objs, template, report) fills an utilities.asset.Report (ok / info / warning / error) and returns a
short summary of what was found, for the Vanilla Template panel."""

import bpy
import numpy as np


WHEEL_NAMES = {'1_1': 'front left', '2_1': 'front right', '1_2': 'rear left', '2_2': 'rear right'}
ROLE_NAMES = {'driver': 'driver', 'codriver': 'co-driver', 'cargo1': 'rear left', 'cargo2': 'rear right',
              'hood': 'hood', 'trunk': 'trunk'}
MOTO_WHEELS = {'1': 'front', '2': 'rear'}


def _colors():
    try:
        from . import model_check
        return model_check.COLORS
    except Exception:
        return ((0.95, 0.15, 0.1, 1), (1.0, 0.55, 0.05, 1), (0.95, 0.9, 0.1, 1), (0.2, 0.85, 0.25, 1),
                (0.1, 0.7, 0.95, 1), (0.6, 0.3, 0.95, 1), (0.95, 0.3, 0.7, 1), (1, 1, 1, 1))


def clear_preview():
    """Remove the colored check preview (shared with the other kinds)."""
    try:
        from . import model_check
        model_check.clear_preview()
    except Exception:
        import traceback
        traceback.print_exc()


def preview(context, me, groups):
    from . import model_check
    return model_check.preview(context, me, groups)


def _faces_of(me, label):
    face_comp = np.array([label[p.vertices[0]] for p in me.polygons])

    def faces_of(comps):
        wanted = set(int(c) for c in comps)
        return [i for i, c in enumerate(face_comp) if int(c) in wanted]

    return faces_of


def _free(me):
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


def check(context, objs, template, report):
    """Car or motorbike, by the template. Returns the one line summary of what was found ('' on failure)."""
    from . import vehicle_fit as VF
    if VF.is_moto(template):
        return check_moto(context, objs, template, report)
    return check_vehicle(context, objs, template, report)


def check_vehicle(context, objs, template, report, log=None):
    from . import vehicle_fit as VF

    log = {} if log is None else log
    try:
        A = VF.analyze_vehicle(objs, template, log)
    except RuntimeError as error:
        clear_preview()
        report.error(str(error))
        report.info("The wheels must be separate mesh pieces (not merged with the body)")
        return ""

    colors = _colors()
    me = A['me']
    try:
        P = A['P']; label = A['label']; f = A['found']; W = f['wheels']
        size = np.ptp(P, axis=0)
        report.info("Size: %.2f m long, %.2f m wide, %.2f m high" % (size[2], size[0], size[1]))
        if A.get('mirrored') or log.get('pose', {}).get('mirrored'):
            report.info("The model was mirrored; it will be turned around")
        if len(W) == 4:
            report.ok("Wheels: 4 of 4")
        else:
            report.error("Wheels: %d of 4" % len(W))
        for k, w in sorted(W.items()):
            r = w.get('roundness_mm')
            report.info("  %s wheel: diameter %.2f m, roundness %s mm" % (WHEEL_NAMES.get(k, k), w['radius'] * 2, '?' if r is None else '%.1f' % r))
        if f['steering']:
            report.ok("Steering wheel: found")
        else:
            report.warning("Steering wheel: not found (the car drives, the steering wheel does not turn)")
        for role in A['roles']:
            name = ROLE_NAMES.get(role, role)
            if role in f['seats']:
                report.ok("Seat %s: found" % name)
            else:
                report.info("Seat %s: placed as in the template" % name)
        if f['lights']:
            report.ok("Lights: found")
        else:
            report.info("Lights: placed as in the template")
        ops = A['openings']
        for role in A['doors']:
            name = ROLE_NAMES.get(role, role).capitalize()
            if ops.get(role):
                report.ok("%s: a separate part, it will open" % name)
            else:
                report.info("%s: not found (stays fixed)" % name)

        faces_of = _faces_of(me, label)
        groups = [("wheel %s" % WHEEL_NAMES.get(k, k), faces_of(w['components']), colors[1]) for k, w in W.items()]
        if f['steering']:
            groups.append(("steering wheel", faces_of([f['steering']['component']]), colors[2]))
        for j, (role, cs) in enumerate(ops.items()):
            if cs:
                groups.append((ROLE_NAMES.get(role, role), faces_of(cs), colors[(j * 2) % 6 if j % 3 else 0]))
        lights = f['lights'] or {}
        groups.append(("lights", faces_of([c for c in (lights.get('left'), lights.get('right')) if c is not None]), colors[7]))
        try:
            preview(context, me, groups)
        except Exception:
            import traceback
            traceback.print_exc()

        doors = sum(1 for role in A['doors'] if ops.get(role))
        return "%d wheels, steering wheel %s, %d seats, lights %s, %d opening parts" % (
            len(W), "yes" if f['steering'] else "no", len(f['seats']), "yes" if f['lights'] else "no", doors)
    finally:
        _free(me)


def check_moto(context, objs, template, report, log=None):
    from . import moto_fit as MF

    log = {} if log is None else log
    try:
        A = MF.analyze_moto(objs, template, log)
    except RuntimeError as error:
        clear_preview()
        report.error(str(error))
        report.info("The wheels must be separate mesh pieces (not merged with the frame)")
        return ""

    colors = _colors()
    me = A['me']
    try:
        P = A['P']; label = A['label']; f = A['found']; W = f['wheels']; info = A['info']; rider = log.get('rider', {})
        size = np.ptp(P, axis=0)
        report.info("Size: %.2f m long, %.2f m wide, %.2f m high" % (size[2], size[0], size[1]))
        if len(W) == 2:
            report.ok("Wheels: 2 of 2")
        else:
            report.error("Wheels: %d of 2" % len(W))
        for k, w in sorted(W.items()):
            report.info("  %s wheel: diameter %.2f m, roundness %.1f mm" % (MOTO_WHEELS.get(k, k), w['radius'] * 2, w['roundness_mm']))
        scale = rider.get('scale', 1.0)
        report.info("Rider: scale %.2f, hands %+.1f cm from the grips, pelvis %+.1f cm from the seat" % (
            scale, rider.get('hands_cm', 0.0), rider.get('seat_cm', 0.0)))
        from .moto_fit import SCALE_RANGE
        if scale <= SCALE_RANGE[0] + 1e-3 or scale >= SCALE_RANGE[1] - 1e-3:
            report.warning("The motorbike had to be scaled to the limit (%.2f) to fit the vanilla rider: check its size" % scale)
        report.ok("Steering: %d parts turn with the handlebar" % len(info['steer']))
        report.info("Front suspension: %d parts" % len(info['damper']))
        if info['front_light']:
            report.ok("Headlight: found")
        else:
            report.info("Headlight: placed as in the template")

        faces_of = _faces_of(me, label)
        steer = [c for c in info['steer'] if c not in info['damper'] and c not in info['front_light']]
        groups = [("%s wheel" % MOTO_WHEELS.get(k, k), faces_of(w['components']), colors[1]) for k, w in W.items()]
        groups += [("steering", faces_of(steer), colors[4]), ("front suspension", faces_of(info['damper']), colors[3]),
                   ("lights", faces_of(info['front_light'] + info['rear_light']), colors[2])]
        try:
            preview(context, me, groups)
        except Exception:
            import traceback
            traceback.print_exc()

        return "2 wheels, rider scale %.2f, hands %+.0f cm, seat %+.0f cm, %d steering parts" % (
            scale, rider.get('hands_cm', 0.0), rider.get('seat_cm', 0.0), len(info['steer']))
    finally:
        _free(me)


__all__ = ('check', 'check_vehicle', 'check_moto', 'clear_preview', 'WHEEL_NAMES', 'ROLE_NAMES')
