"""Explicit experiment settings and causal clock/cost primitives."""
from dataclasses import dataclass,asdict

@dataclass(frozen=True)
class Variant:
    name: str
    stop_loss: float
    take_profit: float=.20
    holding_seconds: int=300

VARIANTS=(Variant('Zeta 2.1',-.10),Variant('Zeta 2.2',-.05))

@dataclass(frozen=True)
class Timing:
    name: str
    buy_seconds: float
    sell_seconds: float
    basis: str
    # Feed delivery is separate from decision-to-fill and detection-to-fill.
    # None records an unresolved calibration assumption, never silently zero.
    feed_seconds: float | None=None
    def __post_init__(self):
        import math
        if any(not math.isfinite(v) or v<0 for v in (self.buy_seconds,self.sell_seconds)):
            raise ValueError('Invalid order delay')
        if self.feed_seconds is not None and (not math.isfinite(self.feed_seconds) or self.feed_seconds<0):
            raise ValueError('Invalid feed delay')
    def entry_at(self,decision_at):return decision_at+self.buy_seconds
    def exit_at(self,detected_at):return detected_at+self.sell_seconds
    def detect_at(self,chain_crossing_at):
        if self.feed_seconds is None:raise ValueError('Feed delay not calibrated; pass an explicit scenario assumption')
        return chain_crossing_at+self.feed_seconds

TIMINGS=(
 Timing('fast_sensitivity',.5,.5,'Hypothetical sensitivity, not measured landing latency'),
 Timing('observed_mean_proxy',.8641496000036729,.9009818556034459,'Session 80319 trigger-to-observed-confirmed-fill; mixes execution and response observation'),
 Timing('slow_sensitivity',1.4,1.4,'Hypothetical sensitivity near observed successful-fill p95; not calibrated landing latency'),
)

def minimum_tokens(quoted_tokens,buy_slippage_bps=100):
    if quoted_tokens<0 or not 0<=buy_slippage_bps<=10000:raise ValueError('Invalid quote minimum')
    return quoted_tokens*(10000-buy_slippage_bps)//10000

def buy_can_fill(actual_tokens,quoted_tokens,buy_slippage_bps=100):
    return actual_tokens>0 and actual_tokens>=minimum_tokens(quoted_tokens,buy_slippage_bps)

def net_return(cost_lamports,proceeds_lamports,network_fees_lamports):
    """Swap proceeds already contain AMM fees/impact; deposits are not PnL costs."""
    if cost_lamports<=0 or proceeds_lamports<0 or network_fees_lamports<0:raise ValueError('Invalid cash flows')
    return (proceeds_lamports-cost_lamports-network_fees_lamports)/cost_lamports

def protocol(frozen,calibration):
    return dict(schema=1,status='scaffold_only_not_trained',variants=[asdict(v) for v in VARIANTS],
      training=dict(features='Original decision-time feature row, available at local decision; no realized future-delay features',
       target='First observed barrier after delayed actual entry; preserve existing timeout label mapping explicitly during integration',
       auxiliary='Net realized payoff at delayed exit; trigger and fill timestamps stored separately',
       baseline=frozen,hyperparameters='Reuse prior selected settings first; retune cutoff on development data; no assumed transfer of optimum'),
      timing_scenarios=[asdict(t) for t in TIMINGS],calibration=calibration,
      currency=dict(reporting='USD tickets/cap/PnL plus SOL totals',arithmetic='Integer lamports and raw token units for AMM execution',sol_lamports=1000000000,conversion='Existing dated historical SOL/USD artifacts; persist applied rate per entry; never current SOL/USD for historical sizing',barriers='Token SOL proceeds relative to SOL acquisition cost; fixed entry FX for comparable strategy return; FX revaluation separately reported',genesis='Original $1 times proxy return is not a lamport execution ledger'),
      costs=dict(network_lamports_per_submission=10000,roundtrip_lamports_if_both_succeed=20000,
       failed_submission='Charge recorded/scenario network fee, no token fill; no blanket iid failure probability',
       amm_fees='Historical per-event effective LP/protocol/creator rates and integer rounding; missing fee state explicitly unknown',
       deposits='Separate refundable setup capital and cash constraints, not trade losses'),
      execution=dict(buy_slippage_bps=100,sell_minimum_output=0,
       slippage='Quote at construction and actual modeled fill at arrival, using coherent reserves and exact size; never an additional fixed 5pp haircut',
       pricing='Historical physical reserves, virtual reserves and fee accrual; valid self-impact accounting for hypothetical buys/sells',
       no_liquidity='Keep observations; no automatic liquidity filter. Record rejected/nonfillable/zero-proceeds/unresolved outcomes as supported by pool semantics',
       missing_pool_state='Unknown execution outcome, not price-proxy success or assumed total loss',
       counterfactual='Historical order flow does not react to hypothetical orders; impact assumptions and sensitivity must be explicit'),
      replay=dict(ticket_usd=1,initial_cash_usd=100,acquisition_cap_usd=100,pending_entries_consume_capacity=True,
       trading_cap_scope='Replay capital only; no live wallet configuration changes',timeout_clock='300 seconds from modeled buy fill; trigger on clock without waiting for next market swap'),
      data=dict(reuse_existing_corpus=True,genesis_is_exposed=True,
       split='Chronological existing train/development/test manifests; audit all previous exposure before calling any cohort untouched',
       selection='Development-only net-return selection; final holdout only if genuinely unexposed data exists; otherwise explicitly reused evaluation',
       overlap='Label interval extends from decision through final modeled exit/failure resolution; purge overlap across split boundaries',
       precision='Whole-second timestamps plus slot/index order cannot determine exact subsecond spacing; preserve timing uncertainty'),
      pending=['Historical reserve/fee availability audit after archive connection','Reconcile observed trigger mark against executable pool proceeds',
       'Separate feed, order landing and confirmation response latency','Round-trip and concurrent-lot reserve-accounting verification',
       'Audit existing cohort exposure and final evaluation designation','Label generator, training and realistic replay not implemented yet'])
