# Python Linker Baseline

Pi Lite now has a verified Python linker baseline for option-chain-app.

Capabilities:
- direct call linking
- cross-file unique symbol linking
- from-import alias linking
- module alias linking
- graph-level tests for caller to callee linkage
- root-relative symbol IDs

Verified examples:
- compute_greeks_for_buffer(buffer)
- from greeks_v import compute_greeks_for_buffer as greeks
- import greeks_v as gv

Expected edge:
quant_actor.process_payload -> greeks_v.compute_greeks_for_buffer

Latest reported option-chain-app clean rebuild:
- nodes: 4824
- edges: 12718
- RSS: about 23 MB
- absolute path pollution: none

Recommended local tag:
v0.4.2-python-linker-baseline
