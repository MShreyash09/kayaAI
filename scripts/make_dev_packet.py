"""Generate a CLEARLY SYNTHETIC development packet (no real manufacturer, product or buyer).

Usage: uv run python scripts/make_dev_packet.py [out_dir]   (writes spec, data sheet and three bids)
"""

import argparse
from pathlib import Path

from fpdf import FPDF

BANNER = "SYNTHETIC TEST DOCUMENT - fictional parties and products - not a real offer"


def write_pdf(path: Path, pages: list[list[str]], banner: str = BANNER) -> None:
    pdf = FPDF()
    pdf.set_font("Helvetica", size=10)
    for lines in pages:
        pdf.add_page()
        pdf.cell(0, 6, banner, new_x="LMARGIN", new_y="NEXT")
        for line in lines:
            pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))


SPEC = [
    ["Project Kestrel Data Hall 2 - UPS Technical Specification (synthetic)", "Section 26 33 53 Static UPS", "",
     "2.1 The UPS shall be catalogue number SYN-UPS-100K-X.",
     "2.2 The UPS shall have a rated output of not less than 100 kW.",
     "2.3 Output voltage shall be 400 V, three-phase, 50 Hz."],
    ["3. Scope of supply", "",
     "3.1 Battery cabinets with 10 minutes autonomy shall be included in the supply.",
     "3.2 Commissioning by a factory-trained engineer must be included.",
     "3.3 Freight to site must be included.",
     "4.1 Delivery to site shall be within 16 weeks of purchase order."],
]

BID = [
    ["Bidder A Power Systems (fictional) - Commercial Offer BA-Q-0001", "Ref: Project Kestrel UPS package", "",
     "Item 1: UPS, catalogue no. SYN-UPS-100K-X, 1 unit",
     "Output voltage: 400 V, 3-phase",
     "Delivery: 12-14 weeks from receipt of PO"],
    ["Commercial terms", "",
     "Battery cabinets (10 min) are included in this offer.",
     "{commissioning}",
     "Freight to site included.",
     "Installation is excluded and by others."],
    ["Price schedule", "", "{prices}"],
]

DATASHEET = [
    ["SYN-UPS series data sheet (fictional manufacturer: Example Power Co.)", "",
     "Model: SYN-UPS-100K-X",
     "Rated power: 100 kW / 100 kVA",
     "Nominal voltage: 380/400/415 V",
     "Designed for external batteries."],
    ["Environmental", "", "Operating temperature 0-40 C", "Altitude up to 1000 m without derating"],
]

COMMISSIONING = {
    "base": "Commissioning by factory-trained engineer is included.",
    "excl_commissioning": "Commissioning is excluded from this offer.",
    "optional_commissioning": "Commissioning is excluded from this offer.",
}


def _prices(ups: int, battery: int, commissioning: int | None, optional: int | None = None) -> list[str]:
    out = [f"UPS unit: 1 x INR {ups:,} excl. GST", f"Battery cabinets: 2 x INR {battery:,} excl. GST",
           "Freight to site: 1 x INR 50,000 excl. GST"]
    total = ups + 2 * battery + 50_000
    if commissioning:
        out.append(f"Commissioning visit: 1 x INR {commissioning:,} excl. GST")
        total += commissioning
    if optional:
        out.append(f"Optional commissioning: 1 x INR {optional:,} excl. GST")
    return out + [f"Total quoted price: INR {total:,} excl. GST"]


# variant -> (bid filename, price schedule)
OFFERS = {
    "base": ("bid_a.pdf", _prices(4_000_000, 600_000, 200_000)),                  # complete
    "excl_commissioning": ("bid_b.pdf", _prices(3_700_000, 550_000, None)),       # cheapest headline, unpriced gap
    "optional_commissioning": ("bid_c.pdf", _prices(3_900_000, 580_000, None, 150_000)),  # gap priced as option
}


def make(out: Path, variant: str = "base") -> dict[str, Path]:
    name, prices = OFFERS[variant]
    bid = [[x for l in p for x in (prices if l == "{prices}" else [l.format(commissioning=COMMISSIONING[variant])])]
           for p in BID]
    paths = {"specification": out / "specification.pdf", "bid": out / name, "datasheet": out / "datasheet_syn_ups.pdf"}
    write_pdf(paths["specification"], SPEC)
    write_pdf(paths["bid"], bid)
    write_pdf(paths["datasheet"], DATASHEET)
    return paths


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="data/dev/packet01")
    a = ap.parse_args()
    for variant in OFFERS:
        for k, v in make(Path(a.out), variant).items():
            print(variant, k, v)
