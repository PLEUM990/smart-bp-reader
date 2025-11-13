import re, cv2, numpy as np
from paddleocr import PaddleOCR

# ================== CONFIG ==================
BASE_DELTA_Y = 48
LINE_TOL_Y_FACTOR = 0.6
CY_TOL_IN_LINE = 28
MERGE_GAP_FACTOR = 1.9
MIN_GAP_PIX = 36
SAFE_RANGE = {"SYS": (70, 220), "DIA": (40, 150), "PULSE": (35, 200)}
MAX_DIGITS = 3
LABEL_ALIASES = {
    "SYS": {"SYS"},
    "DIA": {"DIA"},
    "PULSE": {"PULSE", "PR", "PUL", "HR", "BPM"},
}

ocr = PaddleOCR(lang='en', use_textline_orientation=True, det_limit_side_len=1280)

def norm_letters(s: str) -> str:
    return re.sub(r'[^A-Z]', '', s.upper().strip())

def map_label(text: str):
    up = norm_letters(text)
    for key, variants in LABEL_ALIASES.items():
        if up in variants:
            return key
    return None

def normalize_digit_like(s: str) -> str:
    s = s.strip()
    repl = {'O': '0','o':'0','I':'1','l':'1','|':'1','❘':'1','S':'5','s':'5','B':'8'}
    return ''.join(repl.get(ch, ch) for ch in s)

def lite_enhance(img):
    return cv2.convertScaleAbs(img, alpha=1.22, beta=8)

def draw_ocr_boxes(frame, ocr_result):
    if not ocr_result or not isinstance(ocr_result, list):
        return []
    lines = ocr_result[0] or []
    drawn = []
    for line in lines:
        if not line or len(line) < 2:
            continue
        box, info = line
        if not info or not box:
            continue
        text, conf = info
        pts = np.array(box).astype(int)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        cx, cy = int(sum(xs)/4), int(sum(ys)/4)

        color = (0, 255, 255)
        up = text.upper()
        if re.search(r"\bSYS\b", up): color = (255, 200, 0)
        elif re.search(r"\bDIA\b", up): color = (255, 0, 0)
        elif re.search(r"\b(PULSE|PR|PUL|HR|BPM)\b", up): color = (255, 0, 255)

        cv2.polylines(frame, [pts], True, color, 2)
        cv2.putText(frame, f"{text} ({conf:.2f})", (x_min, max(12, y_min-6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        drawn.append({
            "text": text.strip(),
            "cx": cx, "cy": cy,
            "x_min": x_min, "x_max": x_max,
            "y_min": y_min, "y_max": y_max,
            "w": max(1, x_max - x_min),
            "h": max(1, y_max - y_min)
        })
    return drawn

def group_by_lines(items):
    if not items:
        return []
    items.sort(key=lambda e: e["cy"])
    groups, cur = [], [items[0]]
    for e in items[1:]:
        last = cur[-1]
        delta_y = max(BASE_DELTA_Y, int(LINE_TOL_Y_FACTOR * (e["h"] + last["h"]) / 2.0))
        if abs(e["cy"] - last["cy"]) <= delta_y:
            cur.append(e)
        else:
            groups.append(cur)
            cur = [e]
    if cur:
        groups.append(cur)
    for g in groups:
        g.sort(key=lambda e: e["cx"])
    return groups

def merge_digits(nums):
    if not nums:
        return []
    for n in nums:
        n["text"] = normalize_digit_like(n["text"])
    digits = [n for n in nums if re.fullmatch(r'\d+', n["text"])]
    if not digits:
        return []
    digits.sort(key=lambda x: x["x_min"])
    widths = [d["w"] for d in digits]
    med_w = np.median(widths) if widths else 16
    base_gap = max(MIN_GAP_PIX, MERGE_GAP_FACTOR * med_w)

    merged, i = [], 0
    while i < len(digits):
        cur = digits[i]
        cur_text, x_right, y_mid = cur["text"], cur["x_max"], cur["cy"]
        j = i + 1
        while j < len(digits):
            nxt = digits[j]
            same_line = abs(nxt["cy"] - y_mid) <= BASE_DELTA_Y
            gap = nxt["x_min"] - x_right
            allow_gap = base_gap * (1.4 if cur_text.endswith('1') else 1.0)
            if same_line and 0 <= gap <= allow_gap:
                cur_text += nxt["text"]
                x_right = max(x_right, nxt["x_max"])
                j += 1
            else:
                break
        merged.append({
            "text": cur_text[:MAX_DIGITS],
            "cx": (cur["x_min"] + x_right) // 2,
            "cy": y_mid,
            "x_min": cur["x_min"],
            "x_max": x_right
        })
        i = j
    return merged

def read_line_to_right(group, start_x, cy_ref):
    parts = []
    for e in group:
        if e["x_min"] >= start_x - 4 and abs(e["cy"] - cy_ref) <= CY_TOL_IN_LINE:
            t = normalize_digit_like(e["text"])
            if re.fullmatch(r'\d+', t):
                parts.append((e["x_min"], t, e))
    if not parts:
        return None, None
    parts.sort(key=lambda x: x[0])
    text = ''.join(p[1] for p in parts)[:MAX_DIGITS]
    first_box = parts[0][2]
    return text, first_box

def find_lonely_one_left(group, x_left_of, cy_ref, max_px=140):
    cand = None
    best_gap = 1e9
    for e in group:
        if e["x_max"] < x_left_of and 0 < (x_left_of - e["x_max"]) <= max_px and abs(e["cy"] - cy_ref) <= CY_TOL_IN_LINE:
            t = normalize_digit_like(e["text"])
            if t == '1':
                gap = x_left_of - e["x_max"]
                if gap < best_gap:
                    best_gap, cand = gap, e
    return cand is not None

def try_prepend_one_if_needed(label_key, text_num, have_left_one):
    rng = SAFE_RANGE.get(label_key)
    if not rng:
        return text_num
    try:
        val = int(text_num)
    except:
        return text_num
    lo, hi = rng
    if val < lo and have_left_one:
        return '1' + text_num
    return text_num

def extract_sys_dia_pulse(groups):
    out = {}
    line_avgs = []
    for g in groups:
        if not g: continue
        ys = [e["cy"] for e in g]
        line_avgs.append((int(sum(ys)/len(ys)), g))
    line_avgs.sort(key=lambda x: x[0])

    for g in groups:
        labels, raw_nums = [], []
        for e in g:
            key = map_label(e["text"])
            if key: labels.append({**e, "key": key})
            else: raw_nums.append(e)
        merged_nums = merge_digits(raw_nums)

        for lab in labels:
            text_right, first_box = read_line_to_right(g, lab["x_max"], lab["cy"])
            candidate = None
            left_one_flag = False

            if text_right and re.fullmatch(r'\d+', text_right):
                candidate = text_right
                left_one_flag = find_lonely_one_left(g, first_box["x_min"], first_box["cy"], max_px=140)

            if not candidate and merged_nums:
                best, best_d = None, 1e9
                for num in merged_nums:
                    d = abs(num["cx"] - lab["cx"])
                    if d < best_d:
                        best_d, best = d, num
                if best:
                    candidate, first_box = best["text"], best
                    left_one_flag = find_lonely_one_left(g, first_box["x_min"], first_box["cy"], max_px=140)

            if candidate:
                candidate = candidate[:MAX_DIGITS]
                candidate = try_prepend_one_if_needed(lab["key"], candidate, left_one_flag)
                out[lab["key"]] = candidate

    if "PULSE" not in out and line_avgs:
        bottom_cy, bottom_line = line_avgs[-1]
        start_x = min(e["x_min"] for e in bottom_line)
        txt, first_box = read_line_to_right(bottom_line, start_x, int(sum([e["cy"] for e in bottom_line])/len(bottom_line)))
        if txt and re.fullmatch(r'\d+', txt):
            left_one_flag = False
            if first_box:
                left_one_flag = find_lonely_one_left(bottom_line, first_box["x_min"], first_box["cy"], max_px=160)
            txt = txt[:MAX_DIGITS]
            txt = try_prepend_one_if_needed("PULSE", txt, left_one_flag)
            out["PULSE"] = txt
    return out

def fallback_numbers_from_lines(groups):
    """
    If we fail to detect explicit SYS/DIA/PULSE labels but have three numeric lines
    aligned vertically, assume they map from top-to-bottom to SYS/DIA/PULSE.
    """
    line_digits = []
    for g in groups:
        if not g:
            continue
        digits = []
        for e in g:
            t = normalize_digit_like(e["text"])
            if re.fullmatch(r'\d+', t):
                digits.append({**e, "text": t})
        if not digits:
            continue
        merged = merge_digits(digits)
        filtered = []
        for m in merged:
            text = m["text"][:MAX_DIGITS]
            if re.fullmatch(r'\d{2,3}', text):
                filtered.append({
                    "text": text,
                    "cx": m["cx"],
                    "cy": m["cy"]
                })
        if not filtered:
            continue
        filtered.sort(key=lambda x: x["cx"])
        cy_avg = int(sum(item["cy"] for item in g) / len(g))
        line_digits.append({"cy": cy_avg, "digits": filtered})
    if len(line_digits) < 3:
        return None
    line_digits.sort(key=lambda x: x["cy"])
    tolerance = 60
    for idx in range(len(line_digits) - 2):
        l1, l2, l3 = line_digits[idx], line_digits[idx+1], line_digits[idx+2]
        if l2["cy"] - l1["cy"] < 18 or l3["cy"] - l2["cy"] < 18:
            continue
        for d1 in l1["digits"]:
            cx_acc = d1["cx"]
            column = [d1]
            ok = True
            for line in (l2, l3):
                match = None
                for cand in line["digits"]:
                    if abs(cand["cx"] - cx_acc) <= tolerance:
                        match = cand
                        break
                if not match:
                    ok = False
                    break
                column.append(match)
                cx_acc = int(sum(c["cx"] for c in column) / len(column))
            if ok:
                avg_cx = int(sum(c["cx"] for c in column) / len(column))
                ordered = column
                return {
                    "values": {
                        "SYS": ordered[0]["text"],
                        "DIA": ordered[1]["text"],
                        "PULSE": ordered[2]["text"]
                    },
                    "avg_cx": avg_cx,
                    "lines": [{"value": c["text"], "cy": c["cy"], "cx": c["cx"]} for c in ordered]
                }
    return None

def run_ocr_and_debug(image_bgr):
    # Returns (values_dict, debug_image_bgr)
    feed = lite_enhance(image_bgr)
    try:
        ocr_result = ocr.ocr(feed)
    except Exception:
        ocr_result = None

    frame = image_bgr.copy()
    items = draw_ocr_boxes(frame, ocr_result) if ocr_result else []
    groups = group_by_lines(items)

    colors = [(255,128,0),(0,255,128),(255,0,255),(128,255,0)]
    for gi, g in enumerate(groups):
        if len(g) < 2: continue
        ymean = int(sum([i["cy"] for i in g]) / len(g))
        cv2.line(frame, (0, ymean), (frame.shape[1]-1, ymean), colors[gi % len(colors)], 1)

    vals = extract_sys_dia_pulse(groups)
    fallback = fallback_numbers_from_lines(groups)
    if fallback:
        column_vals = fallback["values"]
        vals.update(column_vals)
        cx = fallback["avg_cx"]
        cv2.line(frame, (cx, 0), (cx, frame.shape[0]-1), (0, 200, 255), 1)
        for ln in fallback["lines"]:
            cy = ln["cy"]
            cv2.line(frame, (max(0, cx-40), cy), (min(frame.shape[1]-1, cx+40), cy), (0, 200, 255), 1)
            cv2.putText(frame, ln["value"], (cx+4, cy+4),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 200, 255), 1)
    return vals, frame
