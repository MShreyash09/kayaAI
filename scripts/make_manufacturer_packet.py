"""Generate fictional procurement documents to accompany the GVSUPS100KHS data sheet."""

from pathlib import Path

from make_dev_packet import write_pdf


def make(out: Path) -> None:
    banner = "SYNTHETIC PROCUREMENT EXERCISE - fictional buyer and bidder"
    write_pdf(out / "specification.pdf", [[
        "UPS procurement exercise - tender",
        "The UPS shall be catalogue number GVSUPS100KHS.",
        "Rated output shall be at least 100 kW.",
        "Battery cabinets must be included.",
        "Delivery shall be within 12 weeks.",
    ]], banner)
    for filename, scope in [("bid.pdf", "excluded"), ("bid_revised.pdf", "included")]:
        write_pdf(out / filename, [[
            "Example Procurement Supplier - fictional offer",
            "Offered catalogue number GVSUPS100KHS.",
            f"Battery cabinets are {scope} in this offer.",
            "The bidder has yet to confirm delivery.",
        ]], banner)


if __name__ == "__main__":
    make(Path("data/dev/packet02"))
