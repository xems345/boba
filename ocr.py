"""Reads tip images with Tesseract OCR (free, open-source, runs on your PC).
Words Tesseract is not confident about are replaced by [?], so they end up as unknown, never guessed."""

def rebuild(d, min_conf=70):
    lines, order = {}, []
    for i, word in enumerate(d.get("text", [])):
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if not (word or "").strip() or conf < 0:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append(word if conf >= min_conf else "[?]")
    return "\n".join(" ".join(lines[k]) for k in order)

import re as _re
from difflib import SequenceMatcher as _SequenceMatcher

_NUM = _re.compile(r"^(\d{1,2}[.,]\d{1,2}|[1-9]\d{2})$")

def _odds_tokens(d, scale, width, height):
    out = []
    for i, w in enumerate(d.get("text", [])):
        w = (w or "").strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if conf < 40 or not _NUM.match(w):
            continue
        x, y = d["left"][i] / scale, d["top"][i] / scale
        if y < height * 0.5:
            continue  # odds sit in the lower half of a bookmaker screenshot
        v = w.replace(",", ".")
        if "." not in v:
            v = v[0] + "." + v[1:]
        out.append((x + d["width"][i] / scale / 2, float(v), "." in w))
    return out

def odds_pair(gray):
    """Left and right odds (e.g. P1 / P2) read from both polarities, because light buttons and dark panels need different OCR."""
    from PIL import ImageOps
    import pytesseract
    toks = []
    inv = ImageOps.invert(gray)
    for img, psm, scale in ((inv, 11, 2), (inv, 12, 2), (gray, 12, 2), (gray, 12, 3), (gray, 6, 2)):
        try:
            big = img.resize((img.width * scale, img.height * scale))
            d = pytesseract.image_to_data(big, lang="eng", config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
            toks += _odds_tokens(d, scale, gray.width, gray.height)
        except Exception:
            continue
    left = [t for t in toks if t[0] < gray.width * 0.5 and 1.01 <= t[1] <= 30]
    right = [t for t in toks if t[0] >= gray.width * 0.5 and 1.01 <= t[1] <= 30]
    pick = lambda L: (sorted(L, key=lambda t: (not t[2]))[0][1] if L else None)  # prefer values that had a dot
    return pick(left), pick(right)


def find_marks(rgb):
    """Cyan hand-drawn marks (circle / tick) that channels add over a bet: returns [(cx, cy, w, h)] in image pixels."""
    w, h = rgb.size
    sc = 2 if w <= 700 else 3
    small = rgb.resize((max(1, w // sc), max(1, h // sc)))
    px = small.convert("HSV").load()
    W, H = small.size
    mask = [[False] * W for _ in range(H)]
    for y in range(H):
        for x in range(W):
            hh, ss, vv = px[x, y]
            if 114 <= hh <= 140 and ss >= 110 and vv >= 130:
                mask[y][x] = True
    seen = [[False] * W for _ in range(H)]
    out = []
    for y in range(H):
        for x in range(W):
            if mask[y][x] and not seen[y][x]:
                st, pts = [(x, y)], []
                seen[y][x] = True
                while st:
                    a, b = st.pop()
                    pts.append((a, b))
                    for da in (-1, 0, 1):
                        for db in (-1, 0, 1):
                            na, nb = a + da, b + db
                            if 0 <= na < W and 0 <= nb < H and mask[nb][na] and not seen[nb][na]:
                                seen[nb][na] = True
                                st.append((na, nb))
                if len(pts) >= 60:
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    x0, x1, y0, y1 = min(xs) * sc, max(xs) * sc, min(ys) * sc, max(ys) * sc
                    out.append(((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0))
    return out

_DEC = _re.compile(r"^\d{1,2}[.,]\d{1,3}$")

def mark_lines(path, d, scale):
    """Turns each mark into a cell hint using table headings and team rows."""
    from PIL import Image, ImageOps
    import pytesseract

    rgb = Image.open(path).convert("RGB")
    marks = find_marks(rgb)
    if not marks:
        return []
    words = []
    for i, wd in enumerate(d.get("text", [])):
        wd = (wd or "").strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if wd and conf >= 30:
            words.append((wd, (d["left"][i] + d["width"][i] / 2) / scale,
                          (d["top"][i] + d["height"][i] / 2) / scale))

    totals = {}
    for cx, cy, mw, mh in marks:
        x0 = max(0, int(cx - mw / 2 - 22))
        y0 = max(0, int(cy - mh / 2 - 20))
        x1 = min(rgb.width, int(cx + mw / 2 + 22))
        y1 = min(rgb.height, int(cy + mh / 2 + 20))
        crop = ImageOps.autocontrast(ImageOps.grayscale(rgb.crop((x0, y0, x1, y1))))
        crop = crop.resize((crop.width * 3, crop.height * 3))
        try:
            local = pytesseract.image_to_data(
                crop, lang="eng+rus", config="--psm 11", output_type=pytesseract.Output.DICT
            )
        except Exception:
            continue
        for i, text in enumerate(local.get("text", [])):
            text = (text or "").strip()
            try:
                conf = float(local["conf"][i])
            except (TypeError, ValueError):
                conf = -1
            if text and conf >= 30:
                x = x0 + (local["left"][i] + local["width"][i] / 2) / 3
                y = y0 + (local["top"][i] + local["height"][i] / 2) / 3
                words.append((text, x, y))
                if conf >= 70 and _re.fullmatch(r"\d{2,3}[.,][05]", text) and abs(y - cy) <= mh / 3:
                    totals.setdefault((cx, cy), []).append((text, x, y, local["height"][i] / 3))

    heads = [(w.lower(), x, y) for w, x, y in words
             if w.lower() in ("spread", "total", "money", "handicap", "moneyline", "1x2")]
    hy = sum(y for _, _, y in heads) / len(heads) if heads else None
    rows = sorted({round(y / 10) * 10: y for w, x, y in words if hy and y > hy + 15
                   and x < rgb.width * 0.3 and sum(c.isalpha() for c in w) >= 4}.values())
    lines = []
    for cx, cy, mw, mh in marks:
        if hy is not None and cy < hy:
            continue
        parts = []
        col = min(heads, key=lambda t: abs(t[1] - cx)) if heads else None
        if col:
            parts.append("col=" + col[0].capitalize())
        if len(rows) >= 2:
            parts.append("row=" + str(1 + min(range(len(rows)), key=lambda k: abs(rows[k] - cy))))
        # A mark can cover a trailing digit, so keep only fully read decimal prices.
        near = [(abs(x - cx) + abs(y - cy), w) for w, x, y in words
                if _DEC.match(w) and len(w.replace(",", ".").partition(".")[2]) >= 2
                and 1.01 <= float(w.replace(",", ".")) <= 30
                and abs(x - cx) <= mw / 2 + 25 and abs(y - cy) <= mh / 2 + 25]
        total = totals.get((cx, cy), [])
        if col and col[0] == "total" and len(total) == 1:
            value, _, y, h = total[0]
            parts.append("line=" + value.replace(",", "."))
            if not near:
                # Read the price on its own line; the circle can clip its last digit in a wider crop.
                x = col[1]
                price = ImageOps.grayscale(rgb.crop((int(x - 2.2 * h), int(y + 0.8 * h),
                                                     int(x + 2.2 * h), int(y + 2.8 * h))))
                price = price.resize((price.width * 5, price.height * 5))
                price = ImageOps.expand(ImageOps.invert(ImageOps.autocontrast(price)), border=12, fill=255)
                odds = pytesseract.image_to_string(price, lang="eng", config=(
                    "--psm 7 -c tessedit_char_whitelist=0123456789.,"
                )).strip()
                if _re.fullmatch(r"\d{1,2}[.,]\d{2}", odds) and 1.01 <= float(odds.replace(",", ".")) <= 30:
                    near.append((0, odds))
        if near:
            parts.append("odds=" + sorted(near)[0][1].replace(",", "."))
        if parts:
            lines.append("MARK: " + " ".join(parts))
    return lines

def find_blue_buttons(rgb):
    """Filled blue buttons (the outcome a bookmaker site highlights as selected): [(x0, y0, x1, y1)] in pixels."""
    w, h = rgb.size
    sc = 2 if w <= 1200 else 3
    small = rgb.resize((max(1, w // sc), max(1, h // sc)))
    px = small.convert("HSV").load()
    W, H = small.size
    mask = [[False] * W for _ in range(H)]
    for y in range(H):
        for x in range(W):
            hh, ss, vv = px[x, y]
            if 142 <= hh <= 165 and ss >= 100 and vv >= 140:
                mask[y][x] = True
    seen = [[False] * W for _ in range(H)]
    out = []
    for y in range(H):
        for x in range(W):
            if mask[y][x] and not seen[y][x]:
                st, pts = [(x, y)], []
                seen[y][x] = True
                while st:
                    a, b = st.pop()
                    pts.append((a, b))
                    for da, db in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        na, nb = a + da, b + db
                        if 0 <= na < W and 0 <= nb < H and mask[nb][na] and not seen[nb][na]:
                            seen[nb][na] = True
                            st.append((na, nb))
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
                if len(pts) >= 250 and len(pts) / (bw * bh) >= 0.6 and bw >= 8 and bh >= 8:
                    out.append((min(xs) * sc, min(ys) * sc, (max(xs) + 1) * sc, (max(ys) + 1) * sc))
    return sorted(out, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))

def blue_lines(path):
    from collections import Counter
    from PIL import Image, ImageOps
    import pytesseract

    rgb = Image.open(path).convert("RGB")
    lines = []
    for x0, y0, x1, y1 in find_blue_buttons(rgb)[:2]:
        button = rgb.crop((x0, y0, x1, y1))
        width, height = button.size
        label = ImageOps.invert(ImageOps.grayscale(button.crop((0, 0, int(width * 0.45), height))))
        label = label.resize((label.width * 6, label.height * 6))
        selections = []
        for psm in (10, 7):
            raw = pytesseract.image_to_string(
                label, lang="eng", config=f"--psm {psm} -c tessedit_char_whitelist=12Xx"
            ).strip().upper()
            found = _re.findall(r"(?<![A-Z0-9])[12X](?![A-Z0-9])", raw)
            if len(found) == 1:
                selections.append(found[0])

        price = button.crop((int(width * 0.68), 0, width, height))
        price = ImageOps.grayscale(price).resize((price.width * 5, price.height * 5))
        odds = []
        for psm in (7, 8, 10, 13):
            raw = pytesseract.image_to_string(
                price, lang="eng", config=f"--psm {psm} -c tessedit_char_whitelist=0123456789.,"
            ).replace(",", ".")
            found = _re.findall(r"(?<!\d)(\d{1,2}\.\d{1,3})(?!\d)", raw)
            odds.extend(value for value in found if 1.01 <= float(value) <= 30)

        selection_counts = Counter(selections)
        odds_counts = Counter(odds)
        selection = selection_counts.most_common(1)[0][0] if selection_counts else None
        price, count = odds_counts.most_common(1)[0] if odds_counts else (None, 0)
        if selection and selections.count(selection) >= 2 and price and count >= 2:
            lines.append(f"BLUE: odds={price} selection={selection}")
            break
    return lines

def find_white_buttons(rgb):
    """Return broad, light selected-market tiles as (x0, y0, x1, y1) boxes."""
    from PIL import Image

    w, h = rgb.size
    sc = 2 if w <= 1200 else 3
    resampling = getattr(Image, "Resampling", Image).BOX
    small = rgb.resize((max(1, w // sc), max(1, h // sc)), resampling)
    W, H = small.size
    px = small.convert("RGB").load()
    mask = bytearray(W * H)
    for y in range(H):
        for x in range(W):
            r, g, b = px[x, y]
            if min(r, g, b) >= 205 and max(r, g, b) - min(r, g, b) <= 35:
                mask[y * W + x] = 1

    seen = bytearray(W * H)
    out = []
    for start, light in enumerate(mask):
        if not light or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        area = 0
        xmin, ymin, xmax, ymax = W, H, 0, 0
        while stack:
            index = stack.pop()
            y, x = divmod(index, W)
            area += 1
            xmin, xmax = min(xmin, x), max(xmax, x)
            ymin, ymax = min(ymin, y), max(ymax, y)
            for neighbor in (index - W, index + W, index - 1, index + 1):
                if neighbor < 0 or neighbor >= W * H or seen[neighbor] or not mask[neighbor]:
                    continue
                if abs(neighbor - index) == 1 and neighbor // W != y:
                    continue
                seen[neighbor] = 1
                stack.append(neighbor)

        bw, bh = (xmax - xmin + 1) * sc, (ymax - ymin + 1) * sc
        density = area / ((xmax - xmin + 1) * (ymax - ymin + 1))
        if (area >= 250 and bw >= max(80, int(w * 0.2))
                and bh >= max(18, int(w * 0.045))
                and bw / bh >= 2.5 and density >= 0.65):
            out.append((xmin * sc, ymin * sc, (xmax + 1) * sc, (ymax + 1) * sc))
    return sorted(out, key=lambda box: -(box[2] - box[0]) * (box[3] - box[1]))

def _dark_button_surface(rgb, box):
    from PIL import Image, ImageStat

    x0, y0, x1, y1 = box
    if x0 < 0 or y0 < 0 or x1 > rgb.width or y1 > rgb.height:
        return False
    w, h = x1 - x0, y1 - y0
    if w < 20 or h < 10:
        return False
    inset = rgb.crop((x0 + int(w * 0.1), y0 + int(h * 0.2),
                      x1 - int(w * 0.1), y1 - int(h * 0.2)))
    resampling = getattr(Image, "Resampling", Image).BOX
    inset = inset.resize((min(40, inset.width), min(16, inset.height)), resampling)
    means = ImageStat.Stat(inset).mean[:3]
    return sum(means) / 3 < 145 and max(means) - min(means) < 40

def _parse_button_text(raw):
    text = " ".join(raw.replace("−", "-").split()).strip("| ")
    match = _re.fullmatch(
        r"([12Xx])(?:\s*\(\s*([+-])\s*(\d+(?:[.,]\d+)?)\s*\))?\s+(\d{1,2}[.,]\d{1,3}|\d{3})",
        text,
    )
    if not match:
        return None
    selection, sign, line_value, odds = match.groups()
    explicit_odds = not odds.isdigit()
    odds = odds.replace(",", ".")
    if odds.isdigit():
        odds = f"{odds[0]}.{odds[1:]}"
    if not 1.01 <= float(odds) <= 30:
        return None
    selection = selection.upper()
    line = (sign + line_value.replace(",", ".")) if sign else None
    return selection, odds, line, explicit_odds

def _read_button_tile(rgb, box, pytesseract):
    from PIL import Image, ImageOps, ImageStat

    x0, y0, x1, y1 = box
    pad = max(1, int(min(x1 - x0, y1 - y0) * 0.02))
    tile = rgb.crop((max(0, x0 - pad), max(0, y0 - pad),
                     min(rgb.width, x1 + pad), min(rgb.height, y1 + pad)))
    if tile.width < 30 or tile.height < 15:
        return None
    gray = ImageOps.grayscale(tile)
    if ImageStat.Stat(gray).mean[0] < 128:
        gray = ImageOps.invert(gray)
    gray = gray.resize((gray.width * 4, gray.height * 4), Image.Resampling.NEAREST)
    reads = []
    for psm in (6, 7):
        raw = pytesseract.image_to_string(gray, lang="eng", config=f"--psm {psm}")
        parsed = _parse_button_text(raw)
        if parsed is None:
            return None
        reads.append(parsed)
    if reads[0][:3] != reads[1][:3] or not any(read[3] for read in reads):
        return None
    return reads[0][:3]

def button_lines(path):
    """OCR a light selected tile only when its dark neighbor confirms the other side."""
    from PIL import Image
    import pytesseract

    rgb = Image.open(path).convert("RGB")
    for x0, y0, x1, y1 in find_white_buttons(rgb):
        w = x1 - x0
        for direction in (-1, 1):
            for gap in (5, 4, 6, 3, 7, 2, 8, 9, 10, 11, 12):
                if direction < 0:
                    other_box = (x0 - gap - w, y0, x0 - gap, y1)
                else:
                    other_box = (x1 + gap, y0, x1 + gap + w, y1)
                if not _dark_button_surface(rgb, other_box):
                    continue
                selected = _read_button_tile(rgb, (x0, y0, x1, y1), pytesseract)
                other = _read_button_tile(rgb, other_box, pytesseract)
                if selected and other and selected[0] != other[0]:
                    line = f"BUTTON: odds={selected[1]} selection={selected[0]}"
                    if selected[2]:
                        line += f" line={selected[2]}"
                    return [line]
    return []

_TEAM_UI_WORDS = {
    "live", "sport", "sports", "football", "soccer", "basketball", "tennis",
    "volleyball", "hockey", "esports", "dota", "league", "qualifier",
    "match", "summary", "popular", "main", "markets", "total", "points",
    "map", "half", "quarter", "period", "result", "winner", "handicap",
    "over", "under", "hcap", "today", "at", "ancient",
}


def _valid_team_label(text):
    words = [_re.sub(r"[^a-zа-яё0-9]", "", word.lower()) for word in text.split()]
    words = [word for word in words if word]
    return bool(words) and sum(c.isalpha() for word in words for c in word) >= 3 and not all(
        word in _TEAM_UI_WORDS for word in words
    )


# Tesseract repeatedly flattens the umlaut in this small scoreboard font.
_HEADER_TEAM_NAME_CORRECTIONS = {
    "arukiila": "Aruküla",
    "arukila": "Aruküla",
    "arukula": "Aruküla",
}


def _normalize_header_teams(lines):
    normalized = []
    for line in lines:
        prefix, separator, pair = line.partition(":")
        if not separator or prefix.strip() != "SCORE_TEAMS":
            normalized.append(line)
            continue
        names = pair.split("|")
        if len(names) != 2:
            normalized.append(line)
            continue
        corrected = []
        for name in names:
            words = name.split()
            corrected.append(" ".join(
                _HEADER_TEAM_NAME_CORRECTIONS.get(
                    _re.sub(r"[^a-z]", "", word.lower()), word
                )
                for word in words
            ))
        normalized.append(f"{prefix}: {corrected[0]} | {corrected[1]}")
    return normalized


def _header_team_pairs_match(first, second):
    def pair(lines):
        for line in lines:
            prefix, separator, names = line.partition(":")
            sides = names.split("|")
            if separator and prefix.strip() == "SCORE_TEAMS" and len(sides) == 2:
                return tuple(
                    _re.sub(r"[^a-z0-9]", "", side.lower()) for side in sides
                )
        return None

    left, right = pair(first), pair(second)
    if not left or not right:
        return False
    return all(
        _SequenceMatcher(None, left_name, right_name).ratio() >= 0.82
        for left_name, right_name in zip(left, right)
    )


def _header_teams_from_words(words, W, H):
    """Find team labels supported by a central match score or two side scores."""
    y_min, y_max = 0.15 * H, 0.45 * H
    row_tolerance = max(8, 0.012 * H)
    usable = []
    for text, conf, x0, y0, x1, y1 in words:
        text = (text or "").strip()
        if conf < 35 or not text:
            continue
        cy = (y0 + y1) / 2
        if not y_min <= cy <= y_max:
            continue
        usable.append((text, x0, y0, x1, y1, cy))
    usable.sort(key=lambda word: word[5])

    rows = []
    for word in usable:
        if not rows or word[5] - rows[-1]["y"] > row_tolerance:
            rows.append({"y": word[5], "words": [word]})
        else:
            row = rows[-1]
            row["words"].append(word)
            row["y"] = sum(item[5] for item in row["words"]) / len(row["words"])

    def names_in(row, x_min, x_max):
        words_in_run = [
            word for word in row["words"]
            if x_min <= (word[1] + word[3]) / 2 < x_max
            and sum(char.isalpha() for char in word[0]) >= 2
        ]
        words_in_run.sort(key=lambda word: word[1])
        runs, current = [], []
        max_gap = max(18, 0.045 * W)
        for word in words_in_run:
            if current and word[1] - current[-1][3] > max_gap:
                runs.append(current)
                current = []
            current.append(word)
        if current:
            runs.append(current)
        candidates = []
        for run in runs:
            label = " ".join(word[0] for word in run)
            if _valid_team_label(label):
                center = (run[0][1] + run[-1][3]) / 2
                candidates.append((label, center))
        return max(candidates, key=lambda item: len(item[0]), default=None)

    def numbers(word):
        if any(char.isalpha() for char in word[0]):
            return []
        return _re.findall(r"(?<![\d.,])\d{1,3}(?![\d.,])", word[0])

    central_scores = [
        (word[5], (word[1] + word[3]) / 2)
        for word in usable
        if 0.38 * W <= (word[1] + word[3]) / 2 <= 0.62 * W and numbers(word)
    ]

    # Team labels can flank a central score (e.g. esports) even when OCR reads
    # the score a few pixels above the names.
    side_pairs = []
    for row in rows:
        left = names_in(row, 0, 0.42 * W)
        right = names_in(row, 0.58 * W, W)
        if not left or not right or right[1] - left[1] < 0.35 * W:
            continue
        if any(abs(score_y - row["y"]) <= max(18, 0.05 * H) for score_y, _ in central_scores):
            side_pairs.append((left[0], right[0]))
    if side_pairs:
        left, right = side_pairs[0]
        return [f"SCORE_TEAMS: {left} | {right}"]

    # Some scoreboards stack both teams on the left and align their scores on
    # the right; require two independently scored rows before accepting them.
    scored_rows = []
    for row in rows:
        label = names_in(row, 0, 0.58 * W)
        has_score = any(
            (word[1] + word[3]) / 2 >= 0.64 * W and numbers(word)
            for word in row["words"]
        )
        if label and has_score:
            scored_rows.append((row["y"], label))
    pairs = []
    for index, (y_a, team_a) in enumerate(scored_rows):
        for y_b, team_b in scored_rows[index + 1:]:
            gap = y_b - y_a
            if max(18, 0.025 * H) <= gap <= 0.18 * H and abs(team_a[1] - team_b[1]) <= 0.18 * W:
                pairs.append((gap, team_a[0], team_b[0]))
    if pairs:
        _, first, second = min(pairs, key=lambda pair: pair[0])
        return [f"SCORE_TEAMS: {first} | {second}"]

    unscored_rows = []
    for row in rows:
        label = names_in(row, 0, 0.58 * W)
        has_score = any(
            (word[1] + word[3]) / 2 >= 0.64 * W and numbers(word)
            for word in row["words"]
        )
        if label and not has_score:
            unscored_rows.append((row["y"], label))
    if len(unscored_rows) == 2:
        (y_a, first), (y_b, second) = unscored_rows
        gap = y_b - y_a
        if max(18, 0.025 * H) <= gap <= 0.18 * H and abs(first[1] - second[1]) <= 0.18 * W:
            return [f"SCORE_TEAMS: {first[0]} | {second[0]}"]
    return []


def _header_teams_from_image(image, langs="eng+rus"):
    """Read scoreboard labels from a narrow header band, then focused side crops."""
    import pytesseract
    from PIL import Image, ImageOps

    W, H = image.size
    top, bottom = int(0.12 * H), int(0.48 * H)
    crop = ImageOps.autocontrast(ImageOps.grayscale(image.crop((0, top, W, bottom))))
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    scale = 2
    data = pytesseract.image_to_data(
        crop.resize((crop.width * scale, crop.height * scale)), lang=langs,
        config="--psm 6", output_type=pytesseract.Output.DICT
    )
    words = []
    for index, text in enumerate(data.get("text", [])):
        try:
            conf = float(data["conf"][index])
        except (TypeError, ValueError):
            conf = -1
        words.append((
            text, conf,
            data["left"][index] / scale,
            data["top"][index] / scale + top,
            (data["left"][index] + data["width"][index]) / scale,
            (data["top"][index] + data["height"][index]) / scale + top,
        ))
    found = _header_teams_from_words(words, W, H)

    def read_boxes(boxes, psm, scale, language=langs, threshold=None, autocontrast=True):
        found_words = []
        for x0, y0, x1, y1 in boxes:
            crop = ImageOps.grayscale(image.crop((x0, y0, x1, y1)))
            if threshold is not None:
                crop = crop.point(lambda pixel: 255 if pixel > threshold else 0)
            elif autocontrast:
                crop = ImageOps.autocontrast(crop)
            crop = crop.resize((crop.width * scale, crop.height * scale), resampling)
            data = pytesseract.image_to_data(
                crop, lang=language, config=f"--psm {psm}", output_type=pytesseract.Output.DICT
            )
            for index, text in enumerate(data.get("text", [])):
                try:
                    conf = float(data["conf"][index])
                except (TypeError, ValueError):
                    conf = -1
                found_words.append((
                    text, conf,
                    x0 + data["left"][index] / scale,
                    y0 + data["top"][index] / scale,
                    x0 + (data["left"][index] + data["width"][index]) / scale,
                    y0 + (data["top"][index] + data["height"][index]) / scale,
                ))
        return found_words

    def refine_sport_row(candidate):
        sport_top, sport_bottom = int(0.34 * H), int(0.43 * H)
        sport_row = read_boxes((
            (int(0.04 * W), sport_top, int(0.42 * W), sport_bottom),
            (int(0.63 * W), sport_top, int(0.95 * W), sport_bottom),
            (int(0.42 * W), sport_top, int(0.59 * W), sport_bottom),
        ), psm=6, scale=6, language="eng", autocontrast=False)
        refined = _header_teams_from_words(sport_row, W, H)
        return _normalize_header_teams(
            refined if refined and _header_team_pairs_match(candidate, refined) else candidate
        )

    if found:
        return refine_sport_row(found)

    row_top, row_bottom = int(0.21 * H), int(0.32 * H)
    horizontal = read_boxes((
        (int(0.08 * W), row_top, int(0.47 * W), row_bottom),
        (int(0.66 * W), row_top, int(0.96 * W), row_bottom),
    ), psm=7, scale=4)
    score_box = (int(0.43 * W), int(0.22 * H), int(0.58 * W), int(0.29 * H))
    score_words = read_boxes((score_box,), psm=7, scale=4, language="eng")
    focused = horizontal + score_words
    found = _header_teams_from_words(focused, W, H)
    if found:
        return refine_sport_row(found)

    chip_top, chip_bottom = int(0.20 * H), int(0.35 * H)
    chip_words = read_boxes((
        (int(0.04 * W), chip_top, int(0.43 * W), chip_bottom),
        (int(0.60 * W), chip_top, int(0.96 * W), chip_bottom),
    ), psm=6, scale=4, language="eng", threshold=120)
    chip_score = read_boxes((
        (int(0.42 * W), chip_top, int(0.59 * W), chip_bottom),
    ), psm=6, scale=4, language="eng", autocontrast=False)
    found = _header_teams_from_words(chip_words + chip_score, W, H)
    if found:
        return _normalize_header_teams(found)

    stacked = read_boxes(((0, int(0.21 * H), int(0.58 * W), int(0.42 * H)),), psm=6, scale=3)
    return _normalize_header_teams(_header_teams_from_words(stacked, W, H))

def header_teams(d, scale, W, H):
    """Team names printed left and right at the top of a match screen (logo + name on each side)."""
    ws = []
    for i, t in enumerate(d.get("text", [])):
        t = (t or "").strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if conf < 35 or sum(c.isalpha() for c in t) < 2:
            continue
        x0 = d["left"][i] / scale
        y = (d["top"][i] + d["height"][i] / 2) / scale
        if y > 0.4 * H or y < 0.07 * H:  # not the page title at the very top, not the odds area
            continue
        ws.append((x0, x0 + d["width"][i] / scale, y, t))
    ws.sort(key=lambda w: (round(w[2] / 14), w[0]))
    runs, cur = [], []
    for w_ in sorted(ws, key=lambda w: (w[2], w[0])):
        if cur and (abs(w_[2] - cur[-1][2]) > 14 or w_[0] - cur[-1][1] > 0.05 * W):
            runs.append(cur)
            cur = []
        cur.append(w_)
    if cur:
        runs.append(cur)
    items = [((r[0][0] + r[-1][1]) / 2, sum(w[2] for w in r) / len(r), " ".join(w[3] for w in r)) for r in runs]
    best = None
    for a in items:
        for b in items:
            if a[0] < 0.42 * W and b[0] > 0.58 * W and abs(a[1] - b[1]) <= 14:
                if best is None or b[0] - a[0] > best[1][0] - best[0][0]:
                    best = (a, b)
    if best and _valid_team_label(best[0][2]) and _valid_team_label(best[1][2]):
        return [f"TEAMS: {best[0][2]} | {best[1][2]}"]
    return []

def _bet_slip_box(image):
    from PIL import ImageOps
    gray = ImageOps.grayscale(image)
    width, height = gray.size
    start_scan = int(height * 0.55)
    min_run = max(8, int(height * 0.06))
    start = None
    for y in range(start_scan, height):
        bright = sum(gray.crop((0, y, width, y + 1)).histogram()[205:]) / width
        if bright >= 0.58:
            if start is None:
                start = y
        elif start is not None:
            if y - start >= min_run:
                margin = max(3, int(height * 0.015))
                return 0, max(start_scan, start - margin), width, height
            start = None
    if start is not None and height - start >= min_run:
        margin = max(3, int(height * 0.015))
        return 0, max(start_scan, start - margin), width, height
    return None

def _prepare_image(image):
    from PIL import Image, ImageOps, ImageStat
    gray = ImageOps.grayscale(image)
    if ImageStat.Stat(gray.resize((1, 1))).mean[0] < 110:
        gray = ImageOps.invert(gray)
    resampling = getattr(Image, "Resampling", Image).LANCZOS
    gray = gray.resize((gray.width * 2, gray.height * 2), resampling)
    return gray.point(lambda pixel: 255 if pixel >= 170 else 0)

def ocr_image(path, langs="eng+rus", min_conf=70):
    """Returns (text or None, note)."""
    try:
        import pytesseract
        from PIL import Image, ImageOps
    except ImportError:
        return None, "OCR not installed (see README)"
    try:
        original = Image.open(path).convert("RGB")
        crop_box = _bet_slip_box(original)
        slip_text = ""
        if crop_box:
            try:
                slip_img = _prepare_image(original.crop(crop_box))
                slip_data = pytesseract.image_to_data(slip_img, lang=langs, output_type=pytesseract.Output.DICT)
                slip_text = rebuild(slip_data, min_conf)
            except Exception:
                pass
        img = _prepare_image(original)
        d = pytesseract.image_to_data(img, lang=langs, output_type=pytesseract.Output.DICT)
    except Exception as e:
        return None, f"OCR failed: {type(e).__name__}"
    full_text = rebuild(d, min_conf)
    crop_lines = slip_text.splitlines()
    full_lines = full_text.splitlines()
    for line in crop_lines:
        if line in full_lines:
            full_lines.remove(line)
    text = "\n".join(crop_lines + full_lines)
    try:  # grey match title on a light slip is read with low confidence: keep a second, more tolerant copy of that line
        for l in rebuild(d, 35).splitlines():
            if _re.search(r"\s[-\u2013\u2014]\s", l) and _re.search(r"\d{1,3}\s*:\s*\d{1,3}", l) and "[?]" not in l:
                text += "\nHDR: " + l
    except Exception:
        pass
    try:
        scale = img.width / Image.open(path).width
        text += "".join("\n" + ml for ml in mark_lines(path, d, scale))
    except Exception:
        pass
    try:
        im0 = Image.open(path)
        try:
            teams = _header_teams_from_image(original, langs)
        except Exception:
            teams = []
        if not teams:
            teams = header_teams(d, img.width / im0.width, im0.width, im0.height)
        text += "".join("\n" + ln for ln in teams)
        text += "".join("\n" + ln for ln in blue_lines(path))
    except Exception:
        pass
    try:
        text += "".join("\n" + ln for ln in button_lines(path))
    except Exception:
        pass
    try:
        g = ImageOps.grayscale(original)
        l, r = odds_pair(g)
        if l or r:
            text += f"\nODDS: {l if l else '?'} | {r if r else '?'}"
    except Exception:
        pass
    unclear = text.count("[?]")
    return text, f"Tesseract, {unclear} unclear word(s)"
