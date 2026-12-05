"""Анимированные фоны скинов (SVG с CSS-анимацией внутри — работает как background-image)."""
import random


def matrix_rain(w=1200, h=900, cell=20, seed=7):
    rnd = random.Random(seed)
    chars = "0123456789" + "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ" + "01"
    cols = []
    for i in range(w // cell):
        n = rnd.randint(8, 26)
        dur = rnd.uniform(4.5, 11.0)
        delay = -rnd.uniform(0, dur)
        x = i * cell + cell // 2
        spans = []
        for k in range(n):
            op = 1.0 if k == n - 1 else max(0.12, (k + 1) / n * 0.85)
            fill = "#d8ffe0" if k == n - 1 else "#00ff41"
            spans.append(f'<tspan x="{x}" dy="{cell}" fill="{fill}" fill-opacity="{op:.2f}">{rnd.choice(chars)}</tspan>')
        cols.append(f'<text class="c" style="animation-duration:{dur:.2f}s;animation-delay:{delay:.2f}s">{"".join(spans)}</text>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            '<style>text{font:16px "MS Gothic","Courier New",monospace;text-anchor:middle}'
            f'.c{{animation-name:f;animation-timing-function:linear;animation-iteration-count:infinite}}'
            f'@keyframes f{{from{{transform:translateY(-{h // 2 + 300}px)}}to{{transform:translateY({h}px)}}}}</style>'
            + "".join(cols) + '</svg>')


def snow(w=1000, h=800, seed=3):
    rnd = random.Random(seed)
    flakes = []
    for _ in range(90):
        x, r = rnd.uniform(0, w), rnd.uniform(1.2, 3.8)
        dur, sway = rnd.uniform(9, 22), rnd.uniform(10, 40)
        delay = -rnd.uniform(0, dur)
        op = rnd.uniform(.45, .95)
        flakes.append(f'<g class="s" style="animation-duration:{dur:.1f}s;animation-delay:{delay:.1f}s">'
                      f'<circle class="w" cx="{x:.0f}" cy="0" r="{r:.1f}" fill="#fff" fill-opacity="{op:.2f}" '
                      f'style="animation-duration:{dur / 3:.1f}s;--d:{sway:.0f}px"/></g>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            '<style>.s{animation:f linear infinite}.w{animation:sw ease-in-out infinite alternate}'
            f'@keyframes f{{from{{transform:translateY(-20px)}}to{{transform:translateY({h + 20}px)}}}}'
            '@keyframes sw{from{transform:translateX(calc(var(--d) * -1))}to{transform:translateX(var(--d))}}</style>'
            + "".join(flakes) + '</svg>')


def space_sky(w=1600, h=1000, seed=11):
    """Звёздное небо: мерцание, звездопад (падающие звёзды) и медленные кометы."""
    rnd = random.Random(seed)
    parts = []
    for _ in range(220):
        x, y, r = rnd.uniform(0, w), rnd.uniform(0, h), rnd.choice([0.5, 0.7, 0.9, 1.1, 1.4, 1.8])
        col = rnd.choice(["#ffffff", "#dfe6ff", "#c7d4ff", "#fff3d6"])
        dur, delay = rnd.uniform(2.5, 7), -rnd.uniform(0, 7)
        parts.append(f'<circle class="tw" cx="{x:.0f}" cy="{y:.0f}" r="{r}" fill="{col}" '
                     f'style="animation-duration:{dur:.1f}s;animation-delay:{delay:.1f}s"/>')
    # падающие звёзды: короткая яркая черта по диагонали, большую часть цикла не видны
    for i in range(7):
        x, y = rnd.uniform(0, w * 0.75), rnd.uniform(0, h * 0.45)
        dur, delay = rnd.uniform(7, 15), rnd.uniform(0, 14)
        parts.append(f'<g class="sh" style="animation-duration:{dur:.1f}s;animation-delay:{delay:.1f}s">'
                     f'<line x1="{x:.0f}" y1="{y:.0f}" x2="{x - 170:.0f}" y2="{y - 95:.0f}" stroke="url(#tail)" '
                     f'stroke-width="2.2" stroke-linecap="round"/><circle cx="{x:.0f}" cy="{y:.0f}" r="2.2" fill="#fff"/></g>')
    # кометы: светящаяся голова и длинный хвост, пролетают через всё небо
    for i, (y, dur, delay, sc) in enumerate([(h * 0.22, 46, 0, 1.0), (h * 0.62, 63, 24, 0.7)]):
        parts.append(f'<g class="cm" style="animation-duration:{dur}s;animation-delay:-{delay}s">'
                     f'<g transform="translate(0 {y:.0f}) rotate(-12) scale({sc})">'
                     f'<path d="M0 0 L-420 -16 L-420 16 Z" fill="url(#ctail)"/>'
                     f'<circle r="16" fill="url(#chead)"/><circle r="4.5" fill="#fff"/></g></g>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid slice">'
            '<defs>'
            '<linearGradient id="tail" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#9db4ff" stop-opacity="0"/></linearGradient>'
            '<linearGradient id="ctail" x1="1" y1="0" x2="0" y2="0"><stop offset="0" stop-color="#bfe3ff" stop-opacity=".85"/><stop offset=".35" stop-color="#7c8cff" stop-opacity=".35"/><stop offset="1" stop-color="#7c8cff" stop-opacity="0"/></linearGradient>'
            '<radialGradient id="chead"><stop offset="0" stop-color="#fff"/><stop offset=".4" stop-color="#cfe6ff" stop-opacity=".8"/><stop offset="1" stop-color="#7c8cff" stop-opacity="0"/></radialGradient>'
            '</defs><style>'
            '.tw{animation:tw ease-in-out infinite alternate}@keyframes tw{from{opacity:.25}to{opacity:1}}'
            '.sh{opacity:0;animation:sh linear infinite}'
            '@keyframes sh{0%{transform:translate(0,0);opacity:0}1%{opacity:1}6%{transform:translate(520px,290px);opacity:0}100%{transform:translate(520px,290px);opacity:0}}'
            f'.cm{{animation:cm linear infinite}}@keyframes cm{{from{{transform:translateX(-500px)}}to{{transform:translateX({w + 500}px)}}}}'
            '</style>' + "".join(parts) + '</svg>')


def underwater(w=1600, h=1000, seed=5):
    """Подводный пейзаж: лучи света, песчаное дно, колышущиеся водоросли, кораллы, рыбки и поднимающиеся пузыри."""
    rnd = random.Random(seed)
    p = []
    fl = h - 170                                             # «пол» сцены: ниже — песок под плеерами панели
    # лучи света сквозь воду
    for i in range(6):
        x = 120 + i * 270 + rnd.uniform(-40, 40)
        p.append(f'<polygon class="ray" points="{x:.0f},0 {x + 90:.0f},0 {x + 260:.0f},{h} {x + 60:.0f},{h}" fill="#ffffff" '
                 f'style="animation-duration:{rnd.uniform(6, 11):.1f}s;animation-delay:-{rnd.uniform(0, 8):.1f}s"/>')
    # рыбки (простые силуэты) — плывут через экран на разной глубине
    for i in range(5):
        y = rnd.uniform(h * 0.12, fl - 220)
        sc, dur = rnd.uniform(0.6, 1.3), rnd.uniform(28, 55)
        col = rnd.choice(["#ff8a65", "#ffd54f", "#4dd0e1", "#f06292", "#9575cd"])
        p.append(f'<g class="fish" style="animation-duration:{dur:.0f}s;animation-delay:-{rnd.uniform(0, dur):.0f}s">'
                 f'<g transform="translate(0 {y:.0f}) scale({sc:.2f})"><ellipse cx="0" cy="0" rx="26" ry="13" fill="{col}"/>'
                 f'<polygon points="-22,0 -42,-13 -42,13" fill="{col}"/><circle cx="14" cy="-3" r="3" fill="#123"/></g></g>')
    # водоросли: качаются от основания
    for i in range(14):
        x = rnd.uniform(0, w)
        hh = rnd.uniform(140, 340)
        col = rnd.choice(["#2e8b57", "#3fa66b", "#1f7a4d", "#58b368"])
        bend = rnd.uniform(25, 60)
        d = (f"M{x:.0f} {fl + 20} C{x - bend:.0f} {fl - hh * 0.35:.0f} {x + bend:.0f} {fl - hh * 0.65:.0f} {x:.0f} {fl - hh:.0f}")
        p.append(f'<path class="weed" d="{d}" stroke="{col}" stroke-width="{rnd.uniform(9, 16):.0f}" fill="none" '
                 f'stroke-linecap="round" style="animation-duration:{rnd.uniform(3.5, 6.5):.1f}s;animation-delay:-{rnd.uniform(0, 5):.1f}s"/>')
    # кораллы: ветвистые, розовые и оранжевые
    for i in range(7):
        x, col = rnd.uniform(60, w - 60), rnd.choice(["#ff7aa2", "#ff9f68", "#f8607a", "#ffb07c"])
        sw = rnd.uniform(8, 13)
        base = fl - rnd.uniform(20, 45)
        br = [f"M{x:.0f} {base + 30:.0f} L{x:.0f} {base - 70:.0f}",
              f"M{x:.0f} {base - 10:.0f} Q{x - 30:.0f} {base - 30:.0f} {x - 38:.0f} {base - 80:.0f}",
              f"M{x:.0f} {base - 25:.0f} Q{x + 34:.0f} {base - 40:.0f} {x + 40:.0f} {base - 95:.0f}"]
        p.append("".join(f'<path d="{b}" stroke="{col}" stroke-width="{sw:.0f}" fill="none" stroke-linecap="round"/>' for b in br))
    # песчаное дно (поверх оснований)
    p.append(f'<path d="M0 {fl - 30} Q{w * 0.2:.0f} {fl - 80} {w * 0.42:.0f} {fl - 40} T{w * 0.8:.0f} {fl - 50} T{w} {fl - 35} L{w} {h} L0 {h} Z" fill="#f2d78a"/>')
    p.append(f'<path d="M0 {fl} Q{w * 0.25:.0f} {fl - 30} {w * 0.5:.0f} {fl - 5} T{w} {fl - 10} L{w} {h} L0 {h} Z" fill="#e6c46a"/>')
    for _ in range(26):                                     # камешки и ракушки на песке
        x, y = rnd.uniform(0, w), rnd.uniform(fl - 15, h - 8)
        p.append(f'<ellipse cx="{x:.0f}" cy="{y:.0f}" rx="{rnd.uniform(3, 8):.0f}" ry="{rnd.uniform(2, 5):.0f}" fill="#d4ad55"/>')
    # пузыри: поднимаются, слегка покачиваясь
    for _ in range(45):
        x, r = rnd.uniform(0, w), rnd.uniform(3, 12)
        dur = rnd.uniform(8, 18)
        p.append(f'<g class="bub" style="animation-duration:{dur:.1f}s;animation-delay:-{rnd.uniform(0, dur):.1f}s">'
                 f'<circle class="wob" cx="{x:.0f}" cy="{h + 20}" r="{r:.1f}" fill="rgba(255,255,255,.18)" stroke="rgba(255,255,255,.75)" '
                 f'stroke-width="1.4" style="animation-duration:{rnd.uniform(1.8, 3.5):.1f}s"/>'
                 f'<circle cx="{x - r * 0.35:.1f}" cy="{h + 20 - r * 0.35:.1f}" r="{r * 0.25:.1f}" fill="rgba(255,255,255,.85)"/></g>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMax slice">'
            '<style>'
            '.ray{opacity:.06;animation:ray ease-in-out infinite alternate}@keyframes ray{from{opacity:.03}to{opacity:.13}}'
            '.weed{transform-box:fill-box;transform-origin:50% 100%;animation:weed ease-in-out infinite alternate}'
            '@keyframes weed{from{transform:rotate(-5deg)}to{transform:rotate(5deg)}}'
            f'.fish{{animation:fish linear infinite}}@keyframes fish{{from{{transform:translateX(-120px)}}to{{transform:translateX({w + 120}px)}}}}'
            f'.bub{{animation:bub linear infinite}}@keyframes bub{{from{{transform:translateY(0)}}to{{transform:translateY(-{h + 80}px)}}}}'
            '.wob{animation:wob ease-in-out infinite alternate}@keyframes wob{from{transform:translateX(-6px)}to{transform:translateX(6px)}}'
            '</style>' + "".join(p) + '</svg>')
