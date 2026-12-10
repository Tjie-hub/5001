# FWD-PM-CAPACITY-001 · capacity-matched forward test of the T1 trend rule — PROTOCOL DRAFT

**Status:** DRAFT (free-era candidate; nothing risked, **not registered, census unchanged at 615**) ·
**Date:** 2026-12-10 · **Author:** Claude Code session (edge audit 2026-12-10, input 2) ·
**Owner decisions required before freeze:** §6

## 1. Why
D-058/D-059: the T1 (HYP-PM-0010, spec 002) ex-2025 reference edge sits in adv20 < Rp 5bn names; net of modelled cost
the primary cell (Rp 100m per position) is FRICTION (+0.11 %/trade, DK t 0.13), while the Rp 25m small-cap cell is
+0.94 %/trade, t 1.1 — a weak prior, not evidence. FWD-PM-REGIME-002 cannot answer the capacity question: it costs
every trade at a frozen 0.60 % round trip that D-059 recorded as 1–3 pp too low. No test has ever been run **at the
owner's own position size, with real fills**. This draft is that test.

## 2. Specification (to be frozen at registration)
- **Signal:** the T1 rule exactly as frozen in FWD-PM-REGIME-002 (`forward_regime/PROTOCOL.md` §2): no parameter of the
  signal changes. Only the universe, the size and the cost change.
- **Universe at each formation:** names with adv20 (20-session mean value) in **[Rp 1bn, Rp 5bn)** and modelled round
  trip ≤ **1.5 %** at Q_ref (jurnal26 `costmodel.round_trip`, owner fees), computed from data known at t-1.
- **Size:** Q_ref per position (§6). **Execution:** real orders at the pilot size of the capital rule (jurnal26
  `capital_rule.PARAMS_DRAFT`, Rp 10m) on a pre-declared subset, so realised fills exist; the remaining signals are
  paper-recorded at next-open with the modelled cost.
- **Cost:** primary endpoint uses modelled cost at Q_ref (costmodel.py); the realised-fill subset is reported beside it
  and calibrates the model (jurnal26 `realised_cost.py`), never substituted for it after the fact.
- **Endpoint:** per-trade excess return net of modelled cost vs the EW liquid benchmark, entry-date-clustered SE, as in
  REGIME-002.
- **Never back-filled:** no entry before `opened_utc`.

## 3. Decision rule (draft)
To be written with a G0 power computation **before** any forward data exists, under the D-086 stop rule: if power at
the floor effect (proposed: +0.50 %/trade net) is below 20 % within 24 months at the expected signal rate in this
universe, the draft is withdrawn before registration (uncounted), as D-102/D-110/D-113/D-117 were.

## 4. Multiplicity
A capacity-restricted arm is a new arm in the Price-Trend {T1} family: registration raises the census to 616
(rule X8, counted from REGISTERED). The forward design is chosen so that the evidence is prospective; it does not
reuse any in-sample result as confirmation.

## 5. Data and continuity
OHLCV only for the signal (same source as REGIME-002). Monitored by jurnal26 `continuity.py`. Real fills come from the
owner's journal (jurnal26 `realised_cost.py`); record order time and type with each fill from the start.

## 6. Owner decisions before freeze
1. **Q_ref** — the reference position size. Measured (not decided): jurnal26 `capacity.py` position-size note.
2. Whether real pilot orders are placed at all, the pilot subset rule, and the capital allocated (capital rule v0.1).
3. The floor effect and the read schedule for §3.
4. Registration itself (census 615 → 616).
