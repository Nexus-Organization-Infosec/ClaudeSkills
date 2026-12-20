---
name: air-simulation
description: Simulate air flow and heat inside a device (handheld, case, enclosure) to decide vents, fans, ducts and heat-sink layouts - how much air each fan really moves through its slots, how hot the chip gets at sustained load, how many watts it can hold before throttling, and where hot exhaust gets sucked back in. Compares layout scenarios side by side (today vs. options), checks how robust each is, and draws a 2D flow / temperature picture from the real part positions. Use whenever the user invokes /air-simulation or asks "will it overheat", "where should the fan blow out", "can we close these vents", "do we need two fans", "simulate the airflow", "test the cooling scenarios", "is the chip too hot", or before changing any vent, fan, heat pipe or fin stack in a CAD model.
---

# Air simulation

Turn "where should the air go?" into numbers the owner can trust enough to choose by. Two layers, both plain numpy
(reference implementation: `scripts/airsim_template.py`, used for WEDGE-1 as `handheld/tools/airsim.py`):

1. **Network model (the decision numbers).** Each fan is a blower curve `dP = Pmax (1 - (Q/Qmax)^2)` working against its path:
   intake and exhaust openings (orifices, Cd 0.6, mesh open fraction), duct bends (K x dynamic pressure), long internal paths, and
   the fin stack (laminar plate channels, linear in Q). The operating point gives the flow; the fin stack's NTU (Nu 7.54 plate
   channels, copper fin efficiency) gives how much heat that air takes; chip -> TIM/cold plate -> heat pipes (parallel) -> fins -> air
   gives the chip temperature at sustained power and the maximum power before the throttle limit. Hot exhaust re-entering a nearby
   intake is a recirculation fraction that eats into the useful temperature difference.
2. **Flow picture (the explanation).** A 2D lattice-Boltzmann slice at fan height: parts that cut the slice are walls (from the
   project's internals list), the case wall is open only at the scenario's vents, fans are momentum boxes, fin stacks are porous heat
   sources, and a temperature field rides on the flow. Good for showing dead zones and short circuits; a single slice cannot follow air
   that changes height (a duct down to a lower slot row), so decide on the numbers, show the picture.

## Workflow

1. **Collect the real geometry first**: fan sizes and outlet directions, fin stacks (length along the air, width, height, pitch,
   fin thickness), every vent (count, slot size, mesh), heat pipes and how the chip's heat splits between them, the chip's sustained
   power and throttle temperature. Pull positions from the CAD / internals list, not from memory; mark every number you had to
   assume (`# ASSUMED`) at the top of the script so the owner can see what is a guess.
2. **Write the scenarios as data**: always include **today** as the baseline, then each option the owner is weighing, plus the
   obvious failure case if one exists (e.g. "fan has no exit") so the table shows why it is ruled out.
3. **Run**: `python airsim.py` (all scenarios: table + one PNG per scenario), `--only A,G`, `--no-flow`, `--power 9`.
4. **Check robustness before recommending**: multiply the uncertain path resistances x2 / x4 / x8 and re-run; a layout whose ranking
   survives that is a safe pick. Also run a lower and a higher chip power.
5. **Report in plain words**: one table (chip temperature at sustained load, max sustained watts, flow per fan), one line per scenario
   saying what it means for the owner (hotter / louder / throttles / costs battery), the recommendation, and what was assumed. If the
   owner left the choice to you, decide and say why; if a choice costs something the owner owns (battery capacity, a visible new
   opening, a board redesign), ask with AskUserQuestion first.
6. **Keep the chosen scenario in the script** (mark it CHOSEN with the date) so the next change starts from it.

## Rules of thumb it keeps confirming

- Intake and exhaust on the same face within ~15 mm short-circuit: hot air goes straight back in. Put them on different corners.
- An intake right next to the fan's inlet beats a big intake far away (path resistance adds up quickly in a packed case).
- Opening area on the exhaust side matters more than on the intake side once the fin stack is the bottleneck.
- Removing a fan rarely works: the remaining blower's flow does not double, and the second heat pipe loses its sink.
- These are estimates from typical part data: they rank layouts reliably; the absolute degrees need a test on the real device.
