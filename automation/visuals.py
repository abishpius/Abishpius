"""Deterministic article artwork (SVG for the site, PNG with the title for social cards) and diagrams."""
from __future__ import annotations

import hashlib
import html
import math
import random
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .common import write_text

WIDTH, HEIGHT = 1200, 630
DARK, PURPLE, GOLD = (28, 16, 56), (111, 66, 193), (255, 193, 7)

# Icons are polylines and circles on a 100 x 100 grid, for the PNG.
ICONS = {
    "Generative AI & LLMs": {"lines": [[(10, 20), (90, 20), (90, 70), (45, 70), (25, 90), (25, 70), (10, 70), (10, 20)],
                                       [(28, 38), (72, 38)], [(28, 53), (58, 53)]], "circles": []},
    "AI Engineering & Agents": {"lines": [[(50, 50), (50, 16)], [(50, 50), (18, 78)], [(50, 50), (82, 78)]],
                                "circles": [(50, 50, 15), (50, 14, 9), (16, 80, 9), (84, 80, 9)]},
    "Data Science & ML": {"lines": [[(10, 10), (10, 90), (90, 90)], [(22, 72), (42, 48), (60, 58), (86, 22)]],
                          "circles": [(42, 48, 5), (60, 58, 5), (86, 22, 5)]},
    "Cloud & MLOps": {"lines": [[(10, 14), (90, 14), (90, 38), (10, 38), (10, 14)], [(10, 50), (90, 50), (90, 74), (10, 74), (10, 50)],
                                [(50, 74), (50, 92)], [(24, 92), (76, 92)]], "circles": [(24, 26, 4), (24, 62, 4)]},
    "AI Research & Mathematics": {"lines": [[(80, 12), (22, 12), (54, 50), (22, 88), (80, 88)]], "circles": []},
    "Computer Vision & Deep Learning": {"lines": [[(5, 50), (25, 28), (50, 20), (75, 28), (95, 50), (75, 72), (50, 80), (25, 72), (5, 50)]],
                                        "circles": [(50, 50, 17), (50, 50, 6)]},
    "Healthcare & Biomedicine": {"lines": [[(38, 10), (62, 10), (62, 38), (90, 38), (90, 62), (62, 62), (62, 90), (38, 90),
                                            (38, 62), (10, 62), (10, 38), (38, 38), (38, 10)]], "circles": []},
}


def _network(slug: str):
    """A background graph that is unique to, and always the same for, one article."""
    rng = random.Random(int(hashlib.sha256(slug.encode()).hexdigest(), 16))
    points = [(rng.randint(560, WIDTH - 20), rng.randint(20, HEIGHT - 20), rng.choice((3, 4, 6))) for _ in range(26)]
    edges = [(a, b) for i, a in enumerate(points) for b in points[i + 1:] if math.dist(a[:2], b[:2]) < 190]
    return points, edges


def _title_lines(title: str) -> tuple[list[str], int]:
    for width, size in ((20, 68), (24, 58), (29, 48)):
        lines = textwrap.wrap(title, width)
        if len(lines) <= 4:
            return lines, size
    return textwrap.wrap(title, 29, max_lines=5, placeholder="..."), 44


# Flat colour sets for site covers: ground, large shapes, small shapes, highlight.
PALETTES = (("#6f42c1", "#8b5fd1", "#d9c9f5", "#ffc107"), ("#1c1038", "#4a2a8a", "#9b78dc", "#ffc107"),
            ("#ffc107", "#ffd75e", "#6f42c1", "#1c1038"), ("#e4d8f8", "#c9b3ef", "#6f42c1", "#ffc107"))


def _motif(category: str, rng: random.Random, c: tuple) -> list[str]:
    """An abstract picture of the category. Every article gets its own variation."""
    _, big, small, hot = c
    out: list[str] = []
    rect = lambda x, y, w, h, fill, r=0: out.append(f'<rect x="{x:.0f}" y="{y:.0f}" width="{w:.0f}" height="{h:.0f}" rx="{r}" fill="{fill}"/>')
    circle = lambda x, y, r, fill: out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.0f}" fill="{fill}"/>')
    line = lambda pts, color, width: out.append(
        f'<polyline points="{" ".join(f"{x:.0f},{y:.0f}" for x, y in pts)}" fill="none" stroke="{color}" stroke-width="{width}" '
        'stroke-linecap="round" stroke-linejoin="round"/>')
    if category == "Generative AI & LLMs":  # lines of tokens, the next one highlighted
        last = 5
        for row in range(last + 1):
            x = 60
            while x < WIDTH:
                w = rng.choice((60, 90, 130, 180, 240))
                if row < last or x < 420:
                    rect(x, 42 + row * 98, w, 62, rng.choice((big, big, small)), 12)
                elif row == last:
                    rect(x, 42 + row * 98, 150, 62, hot, 12)
                    break
                x += w + 20
    elif category == "AI Engineering & Agents":  # an orchestrator and its workers
        cx, cy, turn, count = rng.randint(430, 770), 315, rng.random() * 6.3, rng.randint(6, 8)
        nodes = [(cx + math.cos(turn + k * 6.283 / count) * 420, cy + math.sin(turn + k * 6.283 / count) * 225) for k in range(count)]
        for x, y in nodes:
            line([(cx, cy), (x, y)], big, 16)
        line([nodes[0], (cx, cy), nodes[count // 2]], hot, 16)
        for k, (x, y) in enumerate(nodes):
            circle(x, y, rng.randint(34, 62), hot if k in (0, count // 2) else small)
        circle(cx, cy, 118, big)
        circle(cx, cy, 74, small)
    elif category == "Data Science & ML":  # a scatter and its fitted curve
        bend, start = rng.uniform(0.7, 2.2), rng.randint(470, 540)
        curve = lambda x: start - (start - 110) * (x / WIDTH) ** bend
        for _ in range(85):
            x = rng.randint(30, WIDTH - 30)
            circle(x, curve(x) + rng.gauss(0, 85), rng.choice((9, 13, 20)), rng.choice((big, big, small)))
        line([(x, curve(x)) for x in range(0, WIDTH + 31, 30)], hot, 14)
    elif category == "Cloud & MLOps":  # racks under changing load
        for col in range(10):
            height = rng.randint(2, 7)
            for level in range(height):
                rect(50 + col * 112, 540 - level * 78, 92, 62, hot if level == height - 1 and height > 5 else big if level % 2 else small, 8)
    elif category == "AI Research & Mathematics":  # interfering waves
        f, g = rng.uniform(1.2, 2.6), rng.uniform(0.6, 1.5)
        for k in range(13):
            pts = [(x, 60 + k * 43 + math.sin(x / WIDTH * 6.283 * f + k * 0.35) * 46 * math.sin(x / WIDTH * 3.142 * g + 0.4)) for x in range(0, WIDTH + 1, 20)]
            line(pts, hot if k == 6 else small if k % 3 == 0 else big, 14 if k == 6 else 8)
    elif category == "Computer Vision & Deep Learning":  # pixels and a detection window
        cx, cy = rng.randint(4, 11), rng.randint(3, 5)
        for x in range(16):
            for y in range(8):
                near = math.dist((x, y * 1.2), (cx, cy * 1.2)) + rng.uniform(-0.8, 0.8)
                if near < 4.6 or rng.random() < 0.3:
                    rect(40 + x * 71, 33 + y * 71, 61, 61, small if near < 2.6 else big, 6)
        left, top = 40 + (cx - 2) * 71 - 5, 33 + (cy - 2) * 71 - 5
        out.append(f'<rect x="{left}" y="{top}" width="355" height="355" fill="none" stroke="{hot}" stroke-width="16" rx="10"/>')
    else:  # a double helix
        turns, shift = rng.uniform(1.3, 2.1), rng.random() * 3
        wave = lambda x, side: 315 + side * 190 * math.sin(x / WIDTH * 6.283 * turns + shift)
        for k, x in enumerate(range(30, WIDTH, 48)):
            line([(x, wave(x, 1)), (x, wave(x, -1))], hot if k % 7 == 3 else big, 14)
        for side in (1, -1):
            line([(x, wave(x, side)) for x in range(0, WIDTH + 1, 20)], small, 24)
    return out


def cover_svg(slug: str, category: str) -> str:
    """Artwork without words: on the site, the title is always next to it."""
    rng = random.Random(int(hashlib.sha256(slug.encode()).hexdigest(), 16))
    colors = rng.choice(PALETTES)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}"><rect width="{WIDTH}" height="{HEIGHT}" '
            f'fill="{colors[0]}"/>{"".join(_motif(category, rng, colors))}</svg>\n')


def cover_png(path: Path, slug: str, title: str, category: str) -> None:
    """Social networks do not accept SVG previews, so they get a PNG that carries the title."""
    image = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(image, "RGBA")
    for x in range(WIDTH):
        t = x / WIDTH
        draw.line([(x, 0), (x, HEIGHT)], fill=tuple(round(a + (b - a) * t) for a, b in zip(DARK, PURPLE)))
    points, edges = _network(slug)
    for a, b in edges:
        draw.line([a[:2], b[:2]], fill=(255, 255, 255, 33), width=2)
    for x, y, r in points:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=(*GOLD, 115))
    at = lambda x, y: (980 + x * 1.5, 400 + y * 1.5)
    for line in ICONS[category]["lines"]:
        draw.line([at(*p) for p in line], fill=GOLD, width=8, joint="curve")
    for x, y, r in ICONS[category]["circles"]:
        draw.ellipse([*at(x - r, y - r), *at(x + r, y + r)], fill=(60, 35, 120), outline=GOLD, width=8)
    draw.rounded_rectangle([70, 70, 134, 78], 4, fill=GOLD)
    draw.text((70, 95), category, font=ImageFont.load_default(28), fill=GOLD)
    lines, size = _title_lines(title)
    for i, line in enumerate(lines):
        draw.text((70, 170 + int(i * size * 1.2)), line, font=ImageFont.load_default(size), fill="white",
                  stroke_width=1, stroke_fill="white")
    draw.text((70, 540), "Abish Pius", font=ImageFont.load_default(28), fill=(255, 255, 255, 217))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, optimize=True)


def write_covers(folder: Path, slug: str, title: str, category: str) -> None:
    write_text(folder / f"{slug}.svg", cover_svg(slug, category))
    cover_png(folder / f"{slug}.png", slug, title, category)


def _layers(nodes: list[dict], edges: list[dict]) -> tuple[dict, set]:
    """Assign each node a row. Edges that close a cycle are reported and ignored for layout."""
    following = {n["id"]: [e["to"] for e in edges if e["from"] == n["id"]] for n in nodes}
    state, back, order = {}, set(), []

    def visit(node):
        state[node] = 1
        for target in following[node]:
            if state.get(target) == 1:
                back.add((node, target))
            elif target not in state:
                visit(target)
        state[node] = 2
        order.append(node)

    for n in nodes:
        if n["id"] not in state:
            visit(n["id"])
    layer = {n["id"]: 0 for n in nodes}
    for node in reversed(order):
        for target in following[node]:
            if (node, target) not in back:
                layer[target] = max(layer[target], layer[node] + 1)
    return layer, back


def diagram_svg(spec: dict) -> str:
    """Draw a top-down flow diagram. Colours come from CSS, so it follows light and dark mode."""
    nodes, edges = spec["nodes"], spec["edges"]
    layer, back = _layers(nodes, edges)
    rows: dict[int, list[dict]] = {}
    for n in nodes:
        rows.setdefault(layer[n["id"]], []).append(n)
    box_w, box_h, gap_x, gap_y, margin = 190, 64, 36, 62, 90
    widest = max(len(r) for r in rows.values())
    width = widest * box_w + (widest - 1) * gap_x + margin * 2
    height = len(rows) * box_h + (len(rows) - 1) * gap_y + 24
    place = {}
    for y, row in rows.items():
        left = (width - len(row) * box_w - (len(row) - 1) * gap_x) / 2
        for i, n in enumerate(row):
            place[n["id"]] = (left + i * (box_w + gap_x), 12 + y * (box_h + gap_y))
    uid = "d" + hashlib.sha256(repr(spec).encode()).hexdigest()[:8]
    paths, labels, side = [], [], 0
    for e in edges:
        (x1, y1), (x2, y2) = place[e["from"]], place[e["to"]]
        skips = layer[e["to"]] - layer[e["from"]]
        if skips == 1:
            a, b = (x1 + box_w / 2, y1 + box_h), (x2 + box_w / 2, y2 - 3)
            path = f"M{a[0]:.0f} {a[1]:.0f}C{a[0]:.0f} {a[1] + 30:.0f} {b[0]:.0f} {b[1] - 30:.0f} {b[0]:.0f} {b[1]:.0f}"
            at = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 4)
        else:  # route around the boxes, alternating sides
            right = side % 2 == 0
            lane = (width - margin + 20 + 12 * (side // 2)) if right else (margin - 20 - 12 * (side // 2))
            side += 1
            edge = box_w if right else 0
            a, b = (x1 + edge, y1 + box_h / 2), (x2 + edge + (3 if right else -3), y2 + box_h / 2)
            path = f"M{a[0]:.0f} {a[1]:.0f}L{lane:.0f} {a[1]:.0f}L{lane:.0f} {b[1]:.0f}L{b[0]:.0f} {b[1]:.0f}"
            at = (lane, (a[1] + b[1]) / 2)
        dashed = ' class="back"' if (e["from"], e["to"]) in back else ""
        paths.append(f'<path d="{path}"{dashed} marker-end="url(#{uid}a)"/>')
        if e["label"]:
            labels.append(f'<text x="{at[0]:.0f}" y="{at[1]:.0f}">{html.escape(e["label"][:28])}</text>')
    boxes = []
    for n in nodes:
        x, y = place[n["id"]]
        lines = textwrap.wrap(n["label"], 23)[:3]
        first = y + box_h / 2 + 5 - (len(lines) - 1) * 8.5
        radius = {"input": 32, "output": 32, "decision": 4, "store": 4}.get(n["kind"], 12)
        boxes.append(f'<g class="node {n["kind"]}"><rect x="{x:.0f}" y="{y:.0f}" width="{box_w}" height="{box_h}" rx="{radius}"/>'
                     + "".join(f'<text x="{x + box_w / 2:.0f}" y="{first + i * 17:.0f}">{html.escape(t)}</text>'
                               for i, t in enumerate(lines)) + "</g>")
    title, text = html.escape(spec["title"]), html.escape(spec["description"])
    return (f'<figure class="diagram"><div class="diagram-scroll" tabindex="0"><svg viewBox="0 0 {width} {height}" '
            f'style="min-width:{min(width, 480)}px;max-width:{width}px" role="img" aria-labelledby="{uid}t {uid}c">'
            f'<title id="{uid}t">{title}</title><desc id="{uid}c">{text}</desc><defs><marker id="{uid}a" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z"/></marker></defs>'
            f'<g class="edges">{"".join(paths)}</g>{"".join(boxes)}<g class="labels">{"".join(labels)}</g></svg></div>'
            f'<figcaption>{title}</figcaption></figure>')
