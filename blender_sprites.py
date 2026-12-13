# -*- coding: utf-8 -*-
"""3D-моделі цілей радара → спрайти «вид згори» зі світлом і тінню (05.12, замість плоских SVG).
Запуск:  F:\\blender\\blender.exe -b -P tools/blender_sprites.py -- <out_dir> [res]
Кожна модель будується з реальних пропорцій (фюзеляж-лофт, крила, кілі, гвинти, двигун, ліхтар),
рендер Cycles, прозорий фон, ніс угору. Потім tools/inline_sprites.py вшиває їх у index.html."""
import bpy, bmesh, math, sys, os

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = ARGS[0] if ARGS else os.path.join(os.path.dirname(__file__), "sprites")
RES = int(ARGS[1]) if len(ARGS) > 1 else 192
ONLY = set(ARGS[2].split(",")) if len(ARGS) > 2 else None
os.makedirs(OUT, exist_ok=True)


def lin(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def reset(ortho=2.3):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.cycles.samples = 96
    sc.cycles.use_denoising = True
    sc.render.resolution_x = sc.render.resolution_y = RES
    sc.render.film_transparent = True
    sc.view_settings.view_transform = 'Standard'
    sc.render.image_settings.file_format = 'PNG'
    sc.render.image_settings.color_mode = 'RGBA'
    w = bpy.data.worlds.new("W")
    sc.world = w
    w.use_nodes = True
    bg = w.node_tree.nodes['Background']
    bg.inputs[0].default_value = (0.42, 0.45, 0.50, 1)
    bg.inputs[1].default_value = 0.75
    cam = bpy.data.cameras.new("C")
    cam.type = 'ORTHO'
    cam.ortho_scale = ortho
    co = bpy.data.objects.new("C", cam)
    co.location = (0, 0, 10)
    sc.collection.objects.link(co)
    sc.camera = co
    key = bpy.data.lights.new("K", 'SUN')
    key.energy = 4.2
    key.angle = math.radians(6)
    ko = bpy.data.objects.new("K", key)
    ko.rotation_euler = (math.radians(28), math.radians(-30), 0)    # світло зліва-спереду: права половина в тіні
    sc.collection.objects.link(ko)
    fill = bpy.data.lights.new("F", 'SUN')
    fill.energy = 0.9
    fo = bpy.data.objects.new("F", fill)
    fo.rotation_euler = (math.radians(-35), math.radians(40), 0)
    sc.collection.objects.link(fo)


MATS = {}


def mat(rgb, rough=0.5, metal=0.15, alpha=1.0, bump=0.06, clear=0.0):
    key = (rgb, rough, metal, alpha, bump)
    if key in MATS:
        return MATS[key]
    m = bpy.data.materials.new("M" + str(len(MATS)))
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*lin(rgb), 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if alpha < 1:
        b.inputs["Alpha"].default_value = alpha
    if clear and "Coat Weight" in b.inputs:
        b.inputs["Coat Weight"].default_value = clear
    if bump > 0:
        n = nt.nodes.new("ShaderNodeTexNoise")
        n.inputs["Scale"].default_value = 45.0
        n.inputs["Detail"].default_value = 6.0
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = bump
        nt.links.new(n.outputs["Fac"], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])
    MATS[key] = m
    return m


def _obj(bm, m, smooth=False, bevel=0.0):
    me = bpy.data.meshes.new("m")
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new("o", me)
    bpy.context.scene.collection.objects.link(o)
    o.data.materials.append(m)
    if smooth:
        for p in me.polygons:
            p.use_smooth = True
    if bevel > 0:
        md = o.modifiers.new("b", "BEVEL")
        md.width = bevel
        md.segments = 3
        md.limit_method = 'ANGLE'
    return o


def loft(secs, m, seg=28, x0=0.0):
    """Фюзеляж: перерізи (y, rx, rz, zc) — еліпс шириною rx, висотою rz, центр на висоті zc."""
    bm = bmesh.new()
    rings = []
    for (y, rx, rz, zc) in secs:
        rx, rz = max(rx, 0.003), max(rz, 0.003)
        rings.append([bm.verts.new((x0 + rx * math.cos(2 * math.pi * i / seg), y, zc + rz * math.sin(2 * math.pi * i / seg)))
                      for i in range(seg)])
    for r0, r1 in zip(rings, rings[1:]):
        for i in range(seg):
            bm.faces.new((r0[i], r0[(i + 1) % seg], r1[(i + 1) % seg], r1[i]))
    bm.faces.new(rings[0])
    bm.faces.new(list(reversed(rings[-1])))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return _obj(bm, m, smooth=True)


def slab(pts, z, th, m, bevel=0.008):
    """Крило/стабілізатор: контур (x, y) згори, товщина th."""
    bm = bmesh.new()
    vb = [bm.verts.new((x, y, z - th / 2)) for x, y in pts]
    vt = [bm.verts.new((x, y, z + th / 2)) for x, y in pts]
    bm.faces.new(vt)
    bm.faces.new(list(reversed(vb)))
    n = len(pts)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((vb[i], vb[j], vt[j], vt[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return _obj(bm, m, bevel=bevel)


def wing(right, z, th, m, bevel=0.008):
    """Симетричне крило: контур правої половини від кореня (x≥0), дзеркалимо."""
    left = [(-x, y) for x, y in reversed(right)]
    return slab(left + right, z, th, m, bevel)


def vfin(x, pts_yz, th, m):
    """Вертикальний кіль у площині YZ на відстані x."""
    bm = bmesh.new()
    vl = [bm.verts.new((x - th / 2, y, z)) for y, z in pts_yz]
    vr = [bm.verts.new((x + th / 2, y, z)) for y, z in pts_yz]
    bm.faces.new(vl)
    bm.faces.new(list(reversed(vr)))
    n = len(pts_yz)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((vl[i], vl[j], vr[j], vr[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return _obj(bm, m, bevel=0.004)


def box(cx, cy, cz, sx, sy, sz, m, bevel=0.01):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x = cx + v.co.x * sx
        v.co.y = cy + v.co.y * sy
        v.co.z = cz + v.co.z * sz
    return _obj(bm, m, bevel=bevel)


def cyl(cx, cy, z0, r, h, m, seg=24):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=seg, radius1=r, radius2=r, depth=h)
    for v in bm.verts:
        v.co.x += cx
        v.co.y += cy
        v.co.z += z0 + h / 2
    return _obj(bm, m, smooth=True, bevel=0.004)


def disc(cx, cy, z, r, m):
    bm = bmesh.new()
    bmesh.ops.create_circle(bm, cap_ends=True, segments=40, radius=r)
    for v in bm.verts:
        v.co.x += cx
        v.co.y += cy
        v.co.z += z
    return _obj(bm, m)


def xfins(right, m, th=0.018, y_axis=True):
    """Х-подібне оперення (ракета, КАБ, Ланцет): права площина, повернута на ±45° навколо осі фюзеляжу."""
    for side, pts in ((1, right), (-1, [(-x, y) for x, y in reversed(right)])):
        for a in (45, -45):
            o = slab(pts, 0.0, th, m, bevel=0.004)
            o.rotation_euler = (0, math.radians(a * side), 0)


def pusher(y, half, m_blade, m_disc):
    """Штовхаючий гвинт (обертається поперек польоту — згори видно «ребром»: смуга + розмиття)."""
    box(0, y, 0, half * 2, 0.025, 0.05, m_blade, bevel=0.008)
    box(0, y, 0, half * 2.1, 0.06, 0.02, m_disc, bevel=0.01)
    loft([(y + 0.05, 0.03, 0.03, 0), (y - 0.01, 0.045, 0.045, 0), (y - 0.05, 0.004, 0.004, 0)], m_blade)


def rotor(cx, cy, z, r, m_disc, m_blade, m_hub):
    disc(cx, cy, z, r, m_disc)
    o = box(0, 0, z + 0.005, r * 1.9, 0.045, 0.012, m_blade, bevel=0.01)     # лопать навколо власної осі
    o.location = (cx, cy, 0)
    o.rotation_euler = (0, 0, math.radians(35))
    cyl(cx, cy, z - 0.05, 0.055, 0.06, m_hub)


def render(name):
    sc = bpy.context.scene
    sc.render.filepath = os.path.join(OUT, name + ".png")
    bpy.ops.render.render(write_still=True)
    ims = sc.render.image_settings                      # ще й WebP — його вшиваємо в index.html (у ~5 разів менший)
    ims.file_format = 'WEBP'
    ims.color_mode = 'RGBA'
    ims.quality = 90
    bpy.data.images['Render Result'].save_render(os.path.join(OUT, name + ".webp"), scene=sc)
    ims.file_format = 'PNG'
    print("SPRITE", name)


# ── моделі (ніс = +Y, довжина ≈ 2 одиниці) ──
def m_shahed(body="#a9afb5", wingc="#a3a9af", canard=False, stripe=None, nose=1.0):
    mb, mw, md = mat(body, 0.55), mat(wingc, 0.55), mat("#3b3f44", 0.6)
    loft([(nose, .006, .006, 0), (nose - .05, .05, .05, 0), (nose - .13, .085, .085, 0), (.72, .098, .098, 0),
          (.1, .102, .102, 0), (-.62, .096, .096, 0), (-.9, .07, .07, 0), (-.98, .035, .035, 0)], mb)
    wing([(.07, .30), (.71, -.62), (.71, -.86), (.07, -.80)], 0.0, .04, mw)
    for x in (.715, -.715):
        vfin(x, [(-.52, -.10), (-.90, -.10), (-.94, .17), (-.80, .17)], .022, md)
    if canard:
        wing([(.07, .66), (.24, .58), (.24, .53), (.07, .55)], 0.02, .025, mw)
    if stripe:
        loft([(.36, .104, .104, 0), (.28, .104, .104, 0)], mat(stripe, .5))
    loft([(.96, .02, .02, .07), (.9, .028, .02, .07), (.86, .006, .006, .07)], mat("#222428", .4))   # головка ГСН/антена
    pusher(-1.02, .32, mat("#1f2124", .5), mat("#d0d4d8", .6, alpha=.35, bump=0))


def m_geran3():
    mb, mw, me = mat("#60666d", .45, .25), mat("#5a6067", .45, .25), mat("#34373b", .35, .5)
    loft([(1.0, .006, .006, 0), (.94, .055, .055, 0), (.84, .095, .095, 0), (.6, .108, .108, 0),
          (-.55, .104, .104, 0), (-.86, .075, .075, 0), (-.95, .04, .04, 0)], mb)
    wing([(.08, .36), (.66, -.58), (.66, -.82), (.08, -.77)], 0.0, .04, mw)
    for x in (.665, -.665):
        vfin(x, [(-.50, -.09), (-.86, -.09), (-.9, .16), (-.77, .16)], .022, mat("#2e3135", .6))
    box(0, -.45, .1, .05, .5, .08, me)                                     # пілон
    loft([(.02, .062, .062, .18), (-.02, .078, .078, .18), (-.75, .078, .078, .18), (-.95, .06, .06, .18),
          (-.99, .05, .05, .18)], me)                                      # двигун зверху
    loft([(.025, .05, .05, .18), (.015, .05, .05, .18)], mat("#111214", .3))   # повітрозабірник
    loft([(-.985, .045, .045, .18), (-1.0, .045, .045, .18)], mat("#ff8a2a", .4))


def m_gerbera():
    mb, mw = mat("#d9d3c5", .8, 0), mat("#d2cbbb", .8, 0)
    loft([(1.0, .006, .006, 0), (.92, .06, .045, 0), (.75, .095, .06, 0), (-.85, .09, .06, 0), (-.97, .03, .03, 0)], mb)
    wing([(.07, .30), (.70, -.60), (.70, -.84), (.07, -.78)], 0.0, .045, mw)
    for x in (.29, -.29):
        vfin(x, [(-.38, .02), (-.80, .02), (-.84, .22), (-.66, .22)], .022, mat("#8c8678", .7, 0))
    pusher(-1.0, .3, mat("#2a2b2d", .5), mat("#d0d4d8", .6, alpha=.35, bump=0))


def m_lancet():
    mb, mw = mat("#7d8a6a", .55), mat("#86936f", .55)
    loft([(1.0, .006, .006, 0), (.9, .05, .05, 0), (.75, .082, .082, 0), (-.9, .082, .082, 0), (-.98, .05, .05, 0)], mb)
    loft([(1.0, .006, .006, 0), (.96, .03, .03, 0), (.93, .006, .006, 0)], mat("#26292c", .3))
    xfins([(.06, .50), (.56, .43), (.56, .33), (.06, .30)], mw)
    xfins([(.06, -.52), (.64, -.64), (.64, -.78), (.06, -.84)], mw)
    pusher(-1.0, .22, mat("#1f2124", .5), mat("#d0d4d8", .6, alpha=.35, bump=0))


def m_molniya():
    mb, mw = mat("#97a3ad", .7, 0), mat("#a2adb6", .7, 0)
    loft([(.86, .04, .04, 0), (.8, .085, .075, 0), (.5, .095, .085, 0), (-.5, .07, .06, .02), (-.85, .035, .035, .04)], mb)
    wing([(.08, .44), (.92, .44), (1.0, .40), (1.0, .22), (.92, .18), (.08, .18)], .08, .035, mw)
    wing([(.04, -.62), (.32, -.62), (.36, -.66), (.36, -.78), (.04, -.80)], .04, .025, mw)
    vfin(0, [(-.52, .05), (-.84, .05), (-.86, .28), (-.72, .28)], .02, mat("#8e98a1", .7, 0))
    box(0, .9, 0, .52, .022, .05, mat("#1f2124", .5), bevel=.008)
    box(0, .9, 0, .56, .05, .015, mat("#d0d4d8", .6, alpha=.35, bump=0))


def m_recon():
    mb, mw = mat("#a4adb5", .55, .05), mat("#adb5bc", .55, .05)
    loft([(.88, .03, .03, 0), (.8, .08, .075, 0), (.4, .09, .085, 0), (-.3, .06, .055, .02), (-.78, .03, .03, .04)], mb)
    wing([(.07, .26), (.98, .24), (1.06, .20), (1.06, .10), (.98, .07), (.07, .05)], .08, .03, mw)
    for a in (40, -40):                                                     # V-хвіст
        o = slab([(.0, -.58), (.34, -.70), (.34, -.80), (.0, -.82)] if a > 0 else [(-.34, -.80), (-.34, -.70), (.0, -.58), (.0, -.82)],
                 .04, .02, mw, bevel=.004)
        o.rotation_euler = (0, math.radians(a), 0)
    loft([(.6, .04, .03, .07), (.5, .045, .035, .08), (.4, .03, .02, .07)], mat("#1c2b3a", .15, .6))   # оптика
    box(0, .91, 0, .5, .022, .05, mat("#1f2124", .5), bevel=.008)
    box(0, .91, 0, .54, .05, .015, mat("#d0d4d8", .6, alpha=.35, bump=0))


def m_kub():
    mb, mw = mat("#6f7a68", .55), mat("#788470", .55)
    loft([(.85, .006, .006, 0), (.75, .07, .06, 0), (.45, .12, .1, 0), (-.45, .11, .09, 0), (-.72, .05, .05, 0)], mb)
    wing([(.08, .50), (.86, -.12), (.82, -.44), (.08, -.32)], 0.0, .045, mw)
    for x in (.84, -.84):
        vfin(x, [(-.10, -.06), (-.44, -.06), (-.48, .16), (-.25, .16)], .022, mat("#4b5347", .6))
    pusher(-.76, .26, mat("#1f2124", .5), mat("#d0d4d8", .6, alpha=.35, bump=0))


def _quad(frame="#2b2d31", mot=(.58, .58), arm_w=.085, prop_r=.33, body=None):
    mf, mm = mat(frame, .45, .3), mat("#6b6f75", .3, .8)
    mdisc, mbl = mat("#c9ced4", .5, alpha=.22, bump=0), mat("#161719", .5)
    for sx in (1, -1):
        o = box(0, 0, 0, 1.0, arm_w, .03, mf, bevel=.006)
        o.scale = (math.hypot(*mot) * 2 / 1.0, 1, 1)
        o.rotation_euler = (0, 0, math.atan2(mot[1], mot[0]) * sx)
    for x in (mot[0], -mot[0]):
        for y in (mot[1], -mot[1]):
            cyl(x, y, .015, .07, .07, mm)
            rotor(x, y, .1, prop_r, mdisc, mbl, mm)


def m_fpv():
    _quad()
    box(0, 0, .04, .3, .46, .07, mat("#1b1c1f", .5, .2))
    box(0, -.02, .11, .24, .38, .1, mat("#e3c02a", .5), bevel=.02)        # батарея
    box(0, -.02, .165, .245, .06, .005, mat("#111111", .5), bevel=0)
    box(0, .26, .07, .12, .08, .08, mat("#2a2c2f", .4))                    # камера
    loft([(.31, .03, .03, .07), (.3, .03, .03, .07)], mat("#3b82f6", .1, .5))
    box(0, .32, .02, .05, .25, .02, mat("#ef4444", .4))                    # «бойова частина»


def m_zhdun():
    _quad(frame="#7d838b", mot=(.62, .5), arm_w=.07, prop_r=.36)
    slab([(-.17, .36), (.17, .36), (.2, .1), (.2, -.36), (-.2, -.36), (-.2, .1)], .06, .2, mat("#8f959c", .45, .15), bevel=.06)
    loft([(.47, .06, .06, .02), (.42, .07, .07, .02), (.37, .05, .05, .02)], mat("#1d1f22", .3, .3))
    loft([(.485, .035, .035, .02), (.47, .035, .035, .02)], mat("#4aa3ff", .05, .6))


def m_kab():
    mb, mt, mw = mat("#6f744e", .6, .1), mat("#5d6243", .6, .1), mat("#8b908a", .5, .3)
    loft([(1.0, .02, .02, 0), (.94, .08, .08, 0), (.82, .14, .14, 0), (.62, .172, .172, 0), (-.42, .172, .172, 0),
          (-.66, .13, .13, 0), (-.84, .1, .1, 0), (-.96, .075, .075, 0), (-1.0, .05, .05, 0)], mb)
    loft([(.3, .174, .174, 0), (.25, .174, .174, 0)], mat("#c9b23a", .5))       # маркувальне кільце
    loft([(1.0, .006, .006, 0), (.985, .03, .03, 0), (.96, .006, .006, 0)], mat("#c8ccd0", .3, .7))
    xfins([(.06, -.62), (.31, -.80), (.31, -.97), (.06, -.97)], mt)          # оперення бомби
    box(0, .12, .19, .09, .5, .06, mw)                                       # УМПК: вузол кріплення
    wing([(.04, .17), (1.06, .15), (1.09, .12), (1.06, .07), (.04, .06)], .23, .028, mw)   # розкладні крила
    xfins([(.05, -.86), (.2, -.92), (.2, -1.0), (.05, -1.0)], mw)            # рулі УМПК


def m_cruise():
    mb, mw = mat("#bfc3c8", .45, .25), mat("#b2b7bc", .45, .25)
    loft([(1.0, .006, .006, 0), (.88, .055, .04, 0), (.7, .09, .06, 0), (-.85, .088, .06, 0), (-.98, .05, .04, 0)], mb)
    wing([(.06, .12), (.56, -.03), (.56, -.10), (.06, -.07)], .01, .022, mw)
    xfins([(.05, -.74), (.2, -.86), (.2, -.96), (.05, -.96)], mw)
    loft([(-.98, .035, .03, 0), (-1.02, .035, .03, 0)], mat("#ff8a2a", .4))


def m_ballistic():
    mb = mat("#66704f", .55, .1)
    loft([(1.0, .006, .006, 0), (.86, .05, .05, 0), (.62, .1, .1, 0), (.55, .112, .112, 0), (-.95, .112, .112, 0),
          (-1.0, .1, .1, 0)], mb)
    loft([(.62, .101, .101, 0), (.57, .113, .113, 0)], mat("#d9dbd2", .5))
    xfins([(.1, -.62), (.27, -.84), (.27, -.95), (.1, -.95)], mat("#596244", .55))
    loft([(-1.0, .07, .07, 0), (-1.04, .07, .07, 0)], mat("#ff8a2a", .4))


def m_plane():
    mb, mw, md = mat("#8796a5", .5, .15), mat("#8191a0", .5, .15), mat("#2b2e33", .4, .4)
    loft([(1.0, .012, .006, 0), (.93, .07, .03, 0), (.82, .11, .045, .01), (.64, .13, .065, .03), (.42, .145, .075, .03),
          (.22, .2, .07, .02), (-.3, .2, .07, 0), (-.72, .17, .06, 0), (-.92, .12, .05, 0)], mb)
    for x in (.1, -.1):
        loft([(.25, .07, .06, -.02), (-.85, .07, .06, -.02), (-.98, .06, .055, -.02)], mb, x0=x)
        loft([(-.98, .055, .05, -.02), (-1.0, .055, .05, -.02)], md, x0=x)
    wing([(.12, .46), (.22, .16), (.63, -.30), (.63, -.40), (.18, -.38)], .0, .035, mw)
    wing([(.17, -.6), (.45, -.8), (.45, -.92), (.17, -.9)], -.01, .025, mw)
    wing([(.12, .52), (.3, .44), (.3, .40), (.12, .41)], .03, .02, mw)
    for x in (.2, -.2):
        vfin(x, [(-.44, .05), (-.82, .05), (-.88, .34), (-.70, .34)], .022, mw)
    loft([(.78, .01, .01, .07), (.73, .055, .04, .085), (.62, .07, .05, .095), (.52, .05, .035, .08), (.48, .01, .01, .07)],
         mat("#1e3a52", .08, .7))                                          # ліхтар кабіни


MODELS = {
    "shahed": (lambda: m_shahed(), 2.3),
    "harpiya": (lambda: m_shahed(body="#bca988", wingc="#b6a383", canard=True, stripe="#c2410c", nose=1.04), 2.3),
    "jet_drone": (m_geran3, 2.3),
    "gerbera": (m_gerbera, 2.3),
    "lancet": (m_lancet, 2.3),
    "molniya": (m_molniya, 2.3),
    "recon": (m_recon, 2.3),
    "kub": (m_kub, 2.3),
    "fpv": (m_fpv, 2.1),
    "zhdun": (m_zhdun, 2.2),
    "kab": (m_kab, 2.35),
    "cruise": (m_cruise, 2.3),
    "ballistic": (m_ballistic, 2.3),
    "drone": (lambda: m_shahed(body="#b9b39c", wingc="#b2ac95"), 2.3),
    "plane": (m_plane, 2.15),
}

for name, (fn, ortho) in MODELS.items():
    if ONLY and name not in ONLY:
        continue
    MATS.clear()
    reset(ortho)
    fn()
    render(name)
