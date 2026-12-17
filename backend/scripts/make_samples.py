"""Draw the fictional sample receipts in backend/samples/ (needs Pillow).

The images are already in the project. Run this again to move their dates up to
the current month, so the budgets and monthly summary have fresh data:
    python -m scripts.make_samples
    python -m scripts.seed
"""

import json
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parents[1] / "samples"
INK, SOFT = "#23262b", "#70757d"

MEAL = [("Paneer tikka", 1, 320), ("Veg biryani", 2, 280), ("Garlic naan", 4, 65), ("Sweet lassi", 3, 110)]

# name, style, months ago, day, vendor, address, category, payment, tax %, confidence, reviewed, effect, items
SAMPLES = [
    ("grocery-01", "till", 3, 6, "Green Basket Mart", "14 Lake Road", "Food", "UPI", 5, .97, True, "",
     [("Basmati rice 5kg", 1, 540), ("Toor dal 1kg", 2, 165), ("Sunflower oil 1L", 2, 148), ("Curd 400g", 3, 35)]),
    ("electricity-01", "bill", 3, 12, "Brightgrid Power Co.", "Consumer no. 0042-118", "Electricity", "UPI", 9, .98, True, "",
     [("Energy charge, 212 units", 1, 1378), ("Fixed charge", 1, 150)]),
    ("pharmacy-01", "till", 3, 21, "Wellspring Pharmacy", "3 Temple Street", "Health", "Cash", 12, .91, True, "",
     [("Paracetamol 500mg", 2, 28), ("Vitamin D3 sachets", 4, 62), ("Digital thermometer", 1, 245)]),
    ("cafe-01", "till", 2, 4, "Copper Kettle Cafe", "22 Station Road", "Food", "Card", 5, .95, True, "",
     [("Masala chai", 2, 60), ("Veg club sandwich", 2, 185), ("Lemon cake", 1, 140)]),
    ("internet-01", "bill", 2, 9, "Swiftlane Broadband", "Account SL-77120", "Internet & phone", "Card", 18, .99, True, "",
     [("Fibre 200 Mbps, monthly", 1, 799)]),
    ("cab-01", "till", 2, 17, "Zipp Cabs", "Trip ZC-48213", "Travel", "Wallet", 5, .93, True, "",
     [("Base fare", 1, 80), ("Distance 14.2 km", 1, 256)]),
    ("shoes-01", "till", 1, 8, "Stride & Sole", "Unit 12, City Arcade", "Shopping", "Card", 12, .96, True, "",
     [("Running shoes, size 9", 1, 2899), ("Cotton socks 3 pack", 1, 349)]),
    ("electricity-02", "bill", 1, 12, "Brightgrid Power Co.", "Consumer no. 0042-118", "Electricity", "UPI", 9, .98, True, "",
     [("Energy charge, 178 units", 1, 1157), ("Fixed charge", 1, 150)]),
    ("water-01", "bill", 1, 15, "Clearspring Water Board", "Connection 77-2051", "Other", "UPI", 0, .97, True, "pdf",
     [("Water supply, 14 kL", 1, 336), ("Sewerage charge", 1, 84)]),
    ("grocery-02", "till", 1, 23, "Green Basket Mart", "14 Lake Road", "Food", "UPI", 5, .94, True, "",
     [("Whole wheat atta 10kg", 1, 465), ("Filter coffee 500g", 1, 310), ("Eggs, tray of 30", 1, 210)]),
    ("rent-01", "bill", 0, 1, "Maple Court Residency", "Flat 3B", "Rent", "Other", 0, .97, True, "",
     [("Monthly rent", 1, 14500), ("Maintenance", 1, 1200)]),
    ("internet-02", "bill", 0, 5, "Swiftlane Broadband", "Account SL-77120", "Internet & phone", "Card", 18, .99, True, "",
     [("Fibre 200 Mbps, monthly", 1, 799)]),
    ("electronics-01", "till", 0, 7, "Volt & Wire Electronics", "8 Market Square", "Shopping", "Card", 18, .95, True, "",
     [("Wireless headphones", 1, 3299), ("USB-C cable 2m", 1, 399)]),
    ("restaurant-01", "till", 0, 9, "Saffron Table", "41 Hill View", "Food", "UPI", 5, .96, True, "", MEAL),
    # The same bill photographed twice: shows the duplicate flag.
    ("restaurant-01-again", "till", 0, 9, "Saffron Table", "41 Hill View", "Food", "UPI", 5, .9, True, "tilt", MEAL),
    # Hard to read: shows "Needs review".
    ("fuel-01-blurry", "till", 0, 11, "Highway Star Fuels", "NH 44, Km 212", "Travel", "Cash", 0, .42, False, "blur",
     [("Petrol 12.5 L", 1, 1287.5)]),
    ("hardware-01-cropped", "till", 0, 13, "Nuts & Bolts Hardware", "5 Canal Lane", "Other", "", 18, .55, False, "crop",
     [("LED bulb 9W", 4, 95), ("Extension board", 1, 420), ("Masking tape", 2, 45)]),
]


def font(size: int, bold: bool = False):
    for name in (("segoeuib.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def rs(v: float) -> str:
    return f"₹{v:,.2f}"


def draw(style, when, vendor, address, payment, rate, items, sub, tax, total):
    bill = style == "bill"
    w, pad = (900, 64) if bill else (620, 44)
    im = Image.new("RGB", (w, 1600), "#ffffff" if bill else "#fbfaf5")
    d = ImageDraw.Draw(im)
    y = pad

    def centre(t, size, bold=False, fill=INK):
        nonlocal y
        d.text((w / 2, y), t, font=font(size, bold), fill=fill, anchor="ma")
        y += int(size * 1.45)

    def pair(a, b, size=24, bold=False):
        nonlocal y
        d.text((pad, y), a, font=font(size, bold), fill=INK)
        d.text((w - pad, y), b, font=font(size, bold), fill=INK, anchor="ra")
        y += int(size * 1.6)

    def rule():
        nonlocal y
        y += 10
        for x in range(pad, w - pad, 14):
            d.line((x, y, x + (14 if bill else 7), y), fill=SOFT, width=2)
        y += 18

    if bill:
        d.rectangle((0, 0, w, 170), fill="#15525c")
        d.text((pad, 44), vendor, font=font(42, True), fill="#ffffff")
        d.text((pad, 104), address, font=font(24), fill="#d5e9ea")
        y = 210
        pair("Bill date", when.strftime("%d %B %Y"), 26)
    else:
        centre(vendor, 38, True)
        centre(address, 22, fill=SOFT)
        rule()
        pair("Date", when.strftime("%d %b %Y"))
    rule()
    for name, qty, price in items:
        pair(f"{qty} x {name}" if qty > 1 else name, rs(qty * price))
    rule()
    pair("Subtotal", rs(sub))
    if tax:
        pair(f"GST {rate}%", rs(tax))
    total_y = y
    pair("TOTAL", rs(total), 36, True)
    rule()
    if payment:
        pair("Paid by", payment)
    y += 14
    centre("Thank you", 24)
    centre("SAMPLE - not a real receipt", 18, fill=SOFT)
    return im.crop((0, 0, w, y + pad)), total_y


def finish(im, total_y, effect):
    if effect == "crop":  # the photo stops just above the total
        return im.crop((0, 0, im.width, total_y - 6))
    if effect == "blur":
        return im.filter(ImageFilter.GaussianBlur(4.5))
    if effect == "tilt":
        return im.rotate(-4, expand=True, fillcolor="#6b5a49", resample=Image.Resampling.BICUBIC)
    return im


def month_day(today: date, back: int, day: int) -> date:
    months = today.year * 12 + today.month - 1 - back
    # Never dated in the future, even when run early in the month.
    return date(months // 12, months % 12 + 1, min(day, today.day) if back == 0 else day)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    today, rows = date.today(), []
    for name, style, back, day, vendor, address, cat, pay, rate, conf, reviewed, effect, items in SAMPLES:
        when = month_day(today, back, day)
        sub = sum(q * p for _, q, p in items)
        tax = round(sub * rate / 100, 2)
        total = round(sub + tax, 2)
        im, total_y = draw(style, when, vendor, address, pay, rate, items, sub, tax, total)
        file = f"{name}.pdf" if effect == "pdf" else f"{name}.jpg"
        finish(im, total_y, effect).save(OUT / file, quality=82)
        cropped = effect == "crop"
        rows.append({
            "file": file, "date": when.isoformat(), "vendor": vendor,
            "total": None if cropped else total, "tax": tax or None, "currency": "₹",
            "category": cat, "payment": pay, "confidence": conf, "reviewed": reviewed,
            "items": [{"name": n, "qty": q, "amount": q * p} for n, q, p in items],
        })
    (OUT / "samples.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(rows)} receipts to {OUT}")


if __name__ == "__main__":
    main()
