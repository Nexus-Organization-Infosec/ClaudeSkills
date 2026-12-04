// WEDGE-1 concept shells A-D on the picked DECK-MINI front layout.
// openscad -D SEL="\"B\"" ... ; same front, different body / back.
include <wedge_lib.scad>
SEL = "A";

module seg_puck(r, z0, z1, cb, ct) {       // chamfered ring segment (FRAME style)
    rotate_extrude($fn = 72) polygon([[0, z0], [r - cb, z0], [r, z0 + cb], [r, z1 - ct], [r - ct, z1], [0, z1]]);
}
module seg_solid(z0, z1, cb, ct) hull() for (s = corners) translate([each cpos(s), 0]) seg_puck(R, z0, z1, cb, ct);

module shell_body(style) {
    difference() {
        if (style == "D") {
            union() {
                cg("trim", C_TRIM) seg_solid(0, 6.8, 1.6, 0);
                cg("alu", C_ALU)  seg_solid(7.2, 24.8, 0, 0);
                cg("trim", C_TRIM) seg_solid(25.2, D, 0, 1.6);
                cg("seam", [0.3, 0.31, 0.33]) seg_solid(6.7, 7.3, 0, 0);     // seams
                cg("seam", [0.3, 0.31, 0.33]) seg_solid(24.7, 25.3, 0, 0);
            }
        } else cg("body", C_BODY) outer_solid(style);
        color(style == "D" ? C_ALU : C_BODY) { front_cuts(); port_cuts(); }
    }
}
module concept(style) {
    shell_body(style);
    front_parts();
    port_dummies();
    if (style == "B") {
        for (p = SCREWS) cg("metal", [0.6, 0.62, 0.65]) translate([each p, D - DG - 0.3]) cylinder(d = 3.8, h = 0.3, $fn = 24);
        cg("trim", C_TRIM) translate([each HATCH_C, D - DG - 0.02]) linear_extrude(0.05) difference() { rr2(HATCH, 3); rr2(HATCH - [1, 1], 2.5); }
        // lobe hatches sit on the lowest point of each grip
        for (sx = [-1, 1]) cg("trim", C_TRIM) translate([sx * 71, 4, D - DG - LOBE + 0.6]) linear_extrude(0.05) difference() { rr2([26, 40], 6); rr2([25, 39], 5.5); }
    } else back_marks(style, style == "C" ? 0 : 0);
}
concept(SEL);
