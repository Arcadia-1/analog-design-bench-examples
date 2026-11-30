# Example benches

Each file is the VACASK input that `python3 signoff/run_bench.py <bench> <arguments>` writes for the
arguments shown (it includes your design as `dut.sim`). They are here to be read, copied and changed;
`python3 signoff/run_bench.py deck testbench/<file>.sim` runs a file as it is and keeps its raw files.
`run_bench.py list` shows every argument of every bench.

| File | Written by |
|---|---|
| `vco_point.sim` | `run_bench.py vco_point corner=TT band=1 capb=16 vctrl=1.65` |
| `vco_point_stress.sim` | `run_bench.py vco_point corner=FAST-COLD band=1 capb=0 vctrl=2.5 stress=true` |
| `vco_noise.sim` | `run_bench.py vco_noise corner=TT band=1 capb=16 vctrl=1.65 f_guess=1280000000.0` |
| `vco_push.sim` | `run_bench.py vco_push corner=TT band=1 capb=16 vctrl=1.65` |
| `vco_tune.sim` | `run_bench.py vco_tune corner=TT band=0 capb=16 vctrl=1.65` |
| `vco_cctrl.sim` | `run_bench.py vco_cctrl cases=[[1,16,1.65],[0,16,1.2]]` |
| `cp_static.sim` | `run_bench.py cp_static corner=TT icp=7` |
| `cp_phase.sim` | `run_bench.py cp_phase corner=TT icp=7 vc=1.65` |
| `cp_noise.sim` | `run_bench.py cp_noise ` |
| `cp_mc.sim` | `run_bench.py cp_mc ` |
| `cp_cin.sim` | `run_bench.py cp_cin ` |
| `loop_z.sim` | `run_bench.py loop_z cases=[[4,7,1.65],[0,7,1.65],[7,7,1.65],[4,15,2.2]]` |
| `atest_force.sim` | `run_bench.py atest_force corner=TT v0=0.8` |
| `atest_current.sim` | `run_bench.py atest_current ` |
| `clk_run.sim` | `run_bench.py clk_run corner=TT fv=1600000000.0 n=32` |
| `clk_run_r2_p2.sim` | `run_bench.py clk_run corner=TT fv=1600000000.0 n=10 r=2 p=2 fref=160000000.0 duty=0.6 nper=3` |
| `clk_gate.sim` | `run_bench.py clk_gate corner=TT fv=1600000000.0 p=1` |
| `clk_gate_bypass.sim` | `run_bench.py clk_gate corner=TT fv=200000000.0 p=1 byp=true fref=160000000.0` |
| `clk_cin.sim` | `run_bench.py clk_cin ` |
| `loop_lock.sim` | `run_bench.py loop_lock point=F01 icp=7 lfr=4 par=[1280000000.0,18000000.0,-3000000.0] cin=1e-12 v_start=0.8` |
| `loop_lock_mid.sim` | `run_bench.py loop_lock point=F01 icp=7 lfr=4 par=[1280000000.0,18000000.0,-3000000.0] cin=1e-12` |
| `loop_spur.sim` | `run_bench.py loop_spur point=F01 icp=7 lfr=4 par=[1280000000.0,18000000.0,-3000000.0] cin=1e-12` |
| `loop_gain.sim` | `run_bench.py loop_gain point=F01 icp=7 lfr=4 par=[1280000000.0,18000000.0,-3000000.0] cin=1e-12` |
| `top_off.sim` | `run_bench.py top_off mode=shutdown` |
| `top_run.sim` | `run_bench.py top_run cfg={"band":1,"capb":16,"icp":7,"lfr":4} vtest=1.65` |
| `top_step.sim` | `run_bench.py top_step cfg={"band":1,"capb":16,"icp":7,"lfr":4} vtest=1.65 fb_pre=[1.03e-07,1.28e-07,1.53e-07,1.78e-07] ref_rise=[1.266e-07,1.516e-07,1.766e-07]` |
| `top_icp.sim` | `run_bench.py top_icp cfg={"band":1,"capb":16,"icp":7,"lfr":4} vtest=1.65` |
| `top_vco.sim` | `run_bench.py top_vco corner=SLOW-HOT band=1 capb=0 vtest=2.5` |
| `top_noise.sim` | `run_bench.py top_noise corner=TT cfg={"band":1,"capb":16,"icp":7,"lfr":4} vtest=1.65 f_guess=1280000000.0` |
| `loop_twin.sim` | `run_bench.py loop_twin icp=7 lfr=4 par=[1280000000.0,18000000.0,-3000000.0] cin=1e-12 vtest=1.65 vctrl_xt=1.65 stop=2e-07 end=3.5e-07 ref_rise=[1.2605e-07,1.5105e-07,1.7605e-07,2.0105e-07,2.2605e-07,2.5505e-07,2.8005e-07,3.0505e-07,3.3004999999999997e-07,3.5505e-07] ref_fall=[1.3855e-07,1.6355e-07,1.8855e-07,2.1355e-07,2.3855e-07,2.6755e-07,2.9255e-07,3.1755e-07,3.4254999999999995e-07] fb_pre=[1e-07,1.25e-07,1.5e-07,1.75e-07] grid0=1.95e-07` |

`loop_lock`, `loop_spur` and `loop_gain` are normally run through `run_bench.py system point=F01`, which
measures the VCO parabola (`par`) and its capacitance at `vctrl` (`cin`) first; the four example files use
made-up values.
