"""Read-only, low-confidence visual suggestions for a visible MT5 order dialog.

The custom-drawn bid/ask caption and submit buttons may have no UIA controls.
Nothing here moves the mouse, clicks, types, stores coordinates or reads accounts.
Every suggestion REQUIRES the existing yellow-outline preview and manual check.
"""
from __future__ import annotations

from PIL import Image


def _runs(row):
    import numpy as np
    indices = np.flatnonzero(row)
    if len(indices) == 0:
        return []
    gaps = np.flatnonzero(np.diff(indices) != 1) + 1
    groups = np.split(indices, gaps)
    return [(int(group[0]), int(group[-1]) + 1) for group in groups]


def _whole_bars(row, lettering: int):
    """Runs of one colour with the white lettering inside them counted in."""
    joined=[]
    for a,b in _runs(row):
        if joined and a-joined[-1][1] <= lettering:
            joined[-1][1]=b
            joined[-1][2]+=b-a
        else:
            joined.append([a,b,b-a])
    return [(a,b) for a,b,filled in joined if filled >= (b-a)*.45]


def _is_piece(mask, rect) -> bool:
    """The bar goes on beside it: only the part left or right of the lettering."""
    x0,y0,x1,y1=rect
    beside=(mask[y0+2:y1-2,max(0,x0-40):x0],mask[y0+2:y1-2,x1:x1+40])
    return any(part.size and float(part.mean()) > .25 for part in beside)


def _colours(pixels):
    red,green,blue = pixels[:,:,0],pixels[:,:,1],pixels[:,:,2]
    sell = ((red > 155)&(green > 30)&(green < 165)&(blue < 165)&
            (red > green*1.55)&(red > blue*1.45))
    buy = ((blue > 155)&(green > 45)&
           (blue > red*1.5)&(blue > green*1.15))
    return sell,buy


def describe_order_dialog(image: Image.Image) -> str:
    """What the search saw, for a person who sends the message on."""
    import numpy as np
    pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
    h,w = pixels.shape[:2]
    wide=max(40,int(w*.10))
    rows=[sum(any(b-a >= wide for a,b in _whole_bars(line,12)) for line in mask)
          for mask in _colours(pixels)]
    empty="，整張是黑的" if int(pixels.max()) < 12 else ""
    return f"畫面 {w}×{h}，紅色 {rows[0]} 列、藍色 {rows[1]} 列{empty}"


def detect_order_dialog_regions(image: Image.Image) -> dict[str, tuple[int,int,int,int]]:
    """Return relative rectangles for a unique red Sell / blue Buy quote pair.

    Bid and Ask candidates are located above their matching Sell and Buy
    controls. Empty output means visual identification failed. No price number
    is asserted or OCR'd here; each candidate remains a manual preview only.
    """
    import numpy as np
    pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
    if pixels.ndim != 3:
        return {}
    h,w = pixels.shape[:2]
    if w < 400 or h < 240:
        return {}
    sell,buy=_colours(pixels)

    def pairs(runs, left: int, right: int, max_width: int):
        min_width = max(56, int(w*.12))
        found=[]
        for y in range(int(h*.36), min(int(h*.92),h)):
            reds = [(a,b) for a,b in runs(sell[y])
                    if min_width <= b-a <= max_width]
            blues = [(a,b) for a,b in runs(buy[y])
                     if min_width <= b-a <= max_width]
            for a,b in reds:
                for c,e in blues:
                    width_a,width_b=b-a,e-c
                    gap=c-b
                    if (a >= left and e <= right
                        and 4 <= gap <= max(48,int(w*.08))
                        and .78 <= width_a/width_b <= 1.25):
                        found.append((y,a,b,c,e))
        return found

    regions={}
    if w >= 430 and h >= 320:
        regions=_regions_of(pixels, pairs(_runs, int(w*.08), int(w*.88), int(w*.36)))
        if regions and (_is_piece(sell, regions["order_submit_sell"])
                        or _is_piece(buy, regions["order_submit_buy"])):
            regions={}
    # The above is the window with 「報價圖表」 on a screen at 125%. MT5 starts
    # without that chart: the buttons then reach the edge of a narrower window,
    # and on a screen at 100% the lettering leaves few plain lines of them
    # (使用者 2026-12-28: other people had only the three input boxes found).
    return regions or _regions_of(
        pixels,
        pairs(lambda row: _whole_bars(row, 12), 4, w-4, int(w*.48)),
        only_pair=True,
    )


def _regions_of(pixels, matches, only_pair=False) -> dict[str, tuple[int,int,int,int]]:
    """The four rectangles of one stable pair of bars, or nothing."""
    import numpy as np
    h,w = pixels.shape[:2]
    if len(matches) < 8:
        return {}
    # Require a stable pair of same-sized bars across several scan lines,
    # not two thin market-chart curves with coincidental red/blue pixels.
    clusters={}
    for y,a,b,c,e in matches:
        key=(round(a/12), round(b/12), round(c/12),round(e/12))
        clusters.setdefault(key,[]).append((y,a,b,c,e))
    ordered=sorted(clusters.values(),key=len,reverse=True)
    if len(ordered[0]) < 8:
        return {}
    if len(ordered)>1 and len(ordered[1]) >= (8 if only_pair else len(ordered[0])*.85):
        return {}
    group=sorted(ordered[0])
    ys=[row[0] for row in group]
    if len(set(ys)) < 8 or ys[-1]-ys[0] > 70:
        return {}
    row=group[len(group)//2]
    _,a,b,c,e=row
    # Color-run samples from rows where text does not interrupt the bar.
    y0=min(ys); y1=max(ys)+1
    bw=e-c
    # Keep each preview near the numerals over its matching order side.
    def quote_rect(
        left: int, right: int, start: float, end: float,
    ) -> tuple[int,int,int,int]:
        width = right - left
        return (
            max(0,round(left+width*start)),
            max(0,round(y0-width*.50)),
            min(w,round(left+width*end)),
            min(h,round(y0-width*.30)),
        )

    # MT5 centers the two large quote numbers around the slash between them:
    # Bid sits toward the right edge of the Sell button; Ask starts near the
    # left edge of the Buy button. Symmetric rectangles clipped the Bid tail.
    bid_quote = quote_rect(a, b, .25, 1.00)
    ask_quote = quote_rect(c, e, .00, .70)
    for quote in (bid_quote, ask_quote):
        if quote[2]-quote[0] < 55 or quote[3]-quote[1] < 25:
            return {}
        text_region=pixels[quote[1]:quote[3],quote[0]:quote[2]]
        # Both sides must visibly contain white quote digits. Otherwise do
        # not infer either price location from button colors alone.
        white=(text_region.min(axis=2)>185)
        if int(white.sum()) < 45:
            return {}
        if only_pair:
            # MT5's light colours are bright all over: the digits must stand out.
            light=text_region.mean(axis=2)
            if int((abs(light-np.median(light)) > 60).sum()) < 45:
                return {}
    # Yellow calibration outlines should surround the FULL clickable
    # colored bars, not float inside/above them. All rects are still only
    # preview candidates, never click commands.
    sell_rect=(max(0,a-2),max(0,y0-2),min(w,b+2),min(h,y1+2))
    buy_rect=(max(0,c-2),max(0,y0-2),min(w,e+2),min(h,y1+2))
    if any(v2<=v1 for (v1,v2) in (
        (sell_rect[0],sell_rect[2]),(buy_rect[0],buy_rect[2]),
        (sell_rect[1],sell_rect[3]))):
        return {}
    return {
        "order_submit_sell":sell_rect,
        "order_submit_buy":buy_rect,
        "bid_price_left":bid_quote,
        "ask_price_right":ask_quote,
    }
