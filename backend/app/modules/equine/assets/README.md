# Journal entry PDF assets

`horse-v2.png` is the engraving of `frontend/public/diagrams/horse-v2.svg` (journal `diagram_version` 2) as a 1600 x 1138 px PNG on a
white background. The right side of the horse is this picture mirrored by the renderer; marks keep their coordinates.

Regenerate it (from `frontend/`, which has `sharp`):

    node -e 'require("sharp")("public/diagrams/horse-v2.svg",{density:600}).resize({width:1600,height:1138,fit:"fill"}).flatten({background:"#ffffff"}).png({compressionLevel:9}).toFile("../backend/app/modules/equine/assets/horse-v2.png")'

A new illustration is a new `diagram_version`: add its PNG here and an entry to `PICTURES` in `journal_pdf.py`. Never replace an existing one,
because a mark is a fraction of the picture it was drawn on.
