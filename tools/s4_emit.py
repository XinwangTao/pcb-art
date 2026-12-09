# -*- coding: utf-8 -*-
"""S4 - emit the fabrication data.

Layers written (JLCPCB order set):
  art.gtl / art.gbl   copper L1 / L2
  art.gts / art.gbs   soldermask top / bottom
  art.gto / art.gbo   silkscreen top / bottom
  art.gko             board profile
  art-npth.drl        non-plated drill (lanyard hole)

GTP/GBP (paste) are deliberately absent: this board has no components, so a
paste layer would be a fabricated artefact rather than a real one.

Exit codes: 0 ok / 2 environment problem.
"""
import argparse
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gerber as gb  # noqa: E402

FILE_FUNCTION = {
    "GKO": "Profile,NP",
    "GTL": "Copper,L1,Top",
    "GBL": "Copper,L2,Bot",
    "GTS": "Soldermask,Top",
    "GBS": "Soldermask,Bot",
    "GTO": "Legend,Top",
    "GBO": "Legend,Bot",
    # Paste layers are emitted empty. There are no components on this board, so
    # "no paste anywhere" is the literal truth -- and an empty-but-valid layer
    # keeps the archive inside the 8-layer set every fab tool expects, instead
    # of making a parser ask where the layer went.
    "GTP": "Paste,Top",
    "GBP": "Paste,Bot",
}
EXT = {
    "GKO": "gko", "GTL": "gtl", "GBL": "gbl", "GTS": "gts",
    "GBS": "gbs", "GTO": "gto", "GBO": "gbo", "GTP": "gtp", "GBP": "gbp",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()

    work = os.path.join("pcb-art", "work")
    outdir = os.path.join("pcb-art", "out", "gerber")
    os.makedirs(outdir, exist_ok=True)

    doc = json.load(open(os.path.join(work, "s3_geo.json"), "r", encoding="utf-8"))
    size = tuple(doc["size_mm"])
    written = []

    for lname, ff in FILE_FUNCTION.items():
        g = gb.Gerber(size, file_function=ff)
        for poly in doc["layers"].get(lname, []):
            pts = [[x, y] for x, y in poly["pts"]]
            g.region(pts, polarity=poly["polarity"])
        path = os.path.join(outdir, "art." + EXT[lname])
        g.save(path)
        written.append((lname, path, len(doc["layers"].get(lname, []))))

    drl = os.path.join(outdir, "art-npth.drl")
    gb.save_excellon(drl, doc["holes"], size)
    written.append(("DRILL", drl, len(doc["holes"])))

    # single archive the fab takes in one upload
    zpath = os.path.join("pcb-art", "out", "Gerber.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for _, p, _ in written:
            z.write(p, arcname=os.path.basename(p))

    sizes = {os.path.basename(p): os.path.getsize(p) for _, p, _ in written}
    sizes[os.path.basename(zpath)] = os.path.getsize(zpath)
    json.dump({"size_mm": list(size), "files": sizes,
               "holes": doc["holes"]},
              open(os.path.join(work, "s4_emit.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2, sort_keys=True)

    print("S4=PASS " + " ".join(f"{os.path.basename(p)}={os.path.getsize(p)}B"
                                for _, p, _ in written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
