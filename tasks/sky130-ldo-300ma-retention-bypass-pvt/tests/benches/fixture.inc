* Shared fixture of every bench: supplies, reference, bias source, mode inputs, DUT and load.
*  - VDD feeds the vdd pin; VSS is a 0 V source, so the current of each supply pin is read from its source.
*    A bench may add an AC value or a transient tone to VDD (VDD_AC, VDD_TRAN); its DC value stays {{VDD}} V.
*  - VDDRET is an independent supply at {{VDDRET}} V.
*  - VREF reaches the vref pin through {{R_REF}} ohm.
*  - The bias source delivers {{IBIAS}} A from vdd while the ibias pin is more than about 0.15 V below VDD:
*    I = IBIAS * tanh((V(vdd) - V(ibias)) / 0.05 V).  Its current is part of the current of VDD.
*  - en, ret and byp are driven to VSS (0) or VDD (1) through {{R_CTL}} ohm; cen, crt and cby carry the logic value.
*  - The load is a current sink that needs headroom: I = ILOAD * tanh(VOUT / 0.1 V), with ILOAD = V(ilc) amperes,
*    in parallel with the load capacitor CL.
VDD vdd 0 DC {{VDD}} {{VDD_AC}} {{VDD_TRAN}}
VSS vss 0 DC 0
VRET vddret 0 DC {{VDDRET}}
VREF vrefs 0 DC {{VREF}}
RREF vrefs vref {{R_REF}}
BIB vdd ibias I = {{IBIAS}} * tanh((v(vdd) - v(ibias)) / 0.05)
BEN ens 0 V = v(vdd) * v(cen)
BRT rts 0 V = v(vdd) * v(crt)
BBY bys 0 V = v(vdd) * v(cby)
REN ens en {{R_CTL}}
RRT rts ret {{R_CTL}}
RBY bys byp {{R_CTL}}
XDUT vss vdd vddret vref ibias en ret byp vout {{DUT}}
CL vout 0 {{CL}}
BLOAD vout 0 I = v(ilc) * tanh(v(vout) / 0.1)
