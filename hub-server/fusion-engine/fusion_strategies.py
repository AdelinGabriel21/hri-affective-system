"""Fusion strategies compared by the fusion engine.

Every tick the engine gives all strategies the same inputs: a dict channel -> Reading, with
each channel already normalized against the session's resting baseline to -1..1.

    cv_v, cv_a   facial valence / arousal from the vision module (centered on the resting face)
    eeg_v        frontal alpha asymmetry (approach / withdrawal)
    eeg_a        inverted Neurosity calm score
    polar_a      heart rate up + RMSSD down (sympathetic activation)

A channel is absent when its sensor is missing, stale or not calibrated yet. Each strategy
returns (valence, arousal, extras), both in -1..1; extras are logged for the comparison.
"""
import math
from dataclasses import dataclass


@dataclass
class Reading:
    value: float        # -1..1
    confidence: float   # 0..1, from the sensor (face detection confidence, skin contact, ...)
    fresh: bool         # True if a new message arrived since the previous tick


def clamp(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))


# --------------------------------------------------------------------------- shared output

# 2D Russell circumplex prototypes: (valence, arousal, spread sigma)
EMOTION_PROTOTYPES = {
    "stressed":       (-0.65,  0.75, 0.45),
    "unsure":         (-0.35,  0.20, 0.40),
    "calm_confident": ( 0.45, -0.25, 0.45),
    "joy":            ( 0.75,  0.55, 0.45),
    "neutral":        ( 0.00,  0.00, 0.35),
}


def stress_index(v, a):
    """Maps (valence, arousal) to a 0..1 stress score: high activation + negative valence."""
    return round(clamp(0.6 * max(0.0, a) + 0.4 * max(0.0, -v), 0.0, 1.0), 3)


def classify_circumplex(v, a):
    """Gaussian similarity to each prototype, normalized to probabilities."""
    scores = {
        label: math.exp(-((v - pv) ** 2 + (a - pa) ** 2) / (2.0 * sigma ** 2))
        for label, (pv, pa, sigma) in EMOTION_PROTOTYPES.items()
    }
    total = sum(scores.values())
    probs = {k: round(s / total, 3) for k, s in scores.items()}
    return max(probs, key=probs.get), probs


class PolicyGate:
    """When would this strategy make the robot react? Clear stress for N ticks in a row, plus a cooldown.

    Only ticks in which the robot may act count, so the user always gets N seconds to answer first.

    Every strategy gets its own gate, so shadow strategies report the interventions they *would*
    have triggered; only the driver's gate actually sends robot commands.
    """

    def __init__(self, moods, min_stress, window=5, cooldown=20.0):
        self.moods = moods            # a joyful, excited user also has a high stress index, so the mood counts too
        self.min_stress = min_stress
        self.window = window
        self.cooldown = cooldown
        self.stressed_ticks = 0
        self.last_fired = -math.inf

    def check(self, mood, stress, now, can_act):
        stressed = can_act and mood in self.moods and stress >= self.min_stress
        self.stressed_ticks = self.stressed_ticks + 1 if stressed else 0
        if self.stressed_ticks < self.window or now - self.last_fired < self.cooldown:
            return False
        self.last_fired = now
        return True


class FusionStrategy:
    name = "base"
    description = ""
    extra_fields = ()   # keys of the extras dict, become CSV columns

    def calibrate(self, noise_var):
        """Called once when the baseline is ready, with per-channel noise variance at rest."""

    def update(self, inputs, dt):
        raise NotImplementedError


# --------------------------------------------------------------------------- A0: weighted

class WeightedFusion(FusionStrategy):
    """The previous engine: confidence-weighted average, cross-modal term, EMA smoothing."""
    name = "weighted"
    description = ("Decision-level fusion with hand-set weights scaled by sensor confidence, "
                   "a cross-modal arousal boost and EMA smoothing (previous engine, reference)")

    VALENCE_WEIGHTS = {"cv_v": 0.6, "eeg_v": 0.4}
    AROUSAL_WEIGHTS = {"polar_a": 0.5, "cv_a": 0.3, "eeg_a": 0.2}

    def __init__(self, alpha=0.35):
        self.alpha = alpha
        self.v = 0.0
        self.a = 0.0

    @staticmethod
    def _average(inputs, weights):
        num = den = 0.0
        for ch, w in weights.items():
            r = inputs.get(ch)
            if r is not None and r.confidence > 0.05:
                num += w * r.confidence * r.value
                den += w * r.confidence
        return num / den if den > 0 else None

    def update(self, inputs, dt):
        v = self._average(inputs, self.VALENCE_WEIGHTS)
        a = self._average(inputs, self.AROUSAL_WEIGHTS)
        # Amplify arousal when physiology and a negative face agree
        physio = "polar_a" in inputs or "eeg_a" in inputs
        if v is not None and a is not None and "cv_v" in inputs and physio and v < -0.15 and a > 0.15:
            a = min(1.0, a + 0.25 * abs(v) * a)
        if v is not None:
            self.v = self.alpha * v + (1 - self.alpha) * self.v
        if a is not None:
            self.a = self.alpha * a + (1 - self.alpha) * self.a
        return self.v, self.a, {}


# --------------------------------------------------------------------------- B: fuzzy

def trap(x, a, b, c, d):
    """Trapezoidal membership: rises a->b, 1 on b..c, falls c->d (a == b or c == d = shoulder)."""
    if x < a or x > d:
        return 0.0
    if b <= x <= c:
        return 1.0
    if x < b:
        return (x - a) / (b - a)
    return (d - x) / (d - c)


INPUT_SETS = {
    "low":  (-2.0, -2.0, -0.6, 0.0),
    "mid":  (-0.5, 0.0, 0.0, 0.5),
    "high": (0.0, 0.6, 2.0, 2.0),
}
OUTPUT_SETS = {
    "very_low":  (-2.0, -2.0, -0.85, -0.45),
    "low":       (-0.85, -0.45, -0.45, 0.0),
    "mid":       (-0.4, 0.0, 0.0, 0.4),
    "high":      (0.0, 0.45, 0.45, 0.85),
    "very_high": (0.45, 0.85, 2.0, 2.0),
}
UNIVERSE = [i / 100.0 for i in range(-100, 101)]
OUTPUT_MU = {name: [trap(x, *p) for x in UNIVERSE] for name, p in OUTPUT_SETS.items()}

# (name, weight, antecedent, consequent). Antecedent terms are AND-ed (min); a term is
# (channel, set), or a list of such pairs OR-ed together (max).
# Physiology is the primary arousal cue and the face the primary valence cue, as in
# Mandryk & Atkins (2007); the other sensors confirm or soften with lower rule weights.
AROUSAL_RULES = [
    ("polar high -> high",                  1.0, [("polar_a", "high")], "high"),
    ("polar mid -> mid",                    1.0, [("polar_a", "mid")], "mid"),
    ("polar low -> low",                    1.0, [("polar_a", "low")], "low"),
    ("polar high & face/eeg high -> v.high", 1.0, [("polar_a", "high"), [("cv_a", "high"), ("eeg_a", "high")]], "very_high"),
    ("polar low & face low -> v.low",       1.0, [("polar_a", "low"), ("cv_a", "low")], "very_low"),
    ("face high -> high",                   0.6, [("cv_a", "high")], "high"),
    ("face mid -> mid",                     0.6, [("cv_a", "mid")], "mid"),
    ("face low -> low",                     0.6, [("cv_a", "low")], "low"),
    ("eeg high -> high",                    0.5, [("eeg_a", "high")], "high"),
    ("eeg mid -> mid",                      0.5, [("eeg_a", "mid")], "mid"),
    ("eeg low -> low",                      0.5, [("eeg_a", "low")], "low"),
]
VALENCE_RULES = [
    ("face positive -> high",               1.0, [("cv_v", "high")], "high"),
    ("face neutral -> mid",                 1.0, [("cv_v", "mid")], "mid"),
    ("face negative -> low",                1.0, [("cv_v", "low")], "low"),
    ("face & eeg negative -> v.low",        1.0, [("cv_v", "low"), ("eeg_v", "low")], "very_low"),
    ("face & eeg positive -> v.high",       1.0, [("cv_v", "high"), ("eeg_v", "high")], "very_high"),
    ("eeg positive -> high",                0.5, [("eeg_v", "high")], "high"),
    ("eeg neutral -> mid",                  0.5, [("eeg_v", "mid")], "mid"),
    ("eeg negative -> low",                 0.5, [("eeg_v", "low")], "low"),
]


class FuzzyFusion(FusionStrategy):
    """Mamdani fuzzy inference (min/max, centroid defuzzification), after Mandryk & Atkins (2007)."""
    name = "fuzzy"
    description = ("Mamdani fuzzy rule base mapping sensor channels to arousal and valence "
                   "(adapted from Mandryk & Atkins, 2007, IJHCS 65(4)); rules with a missing "
                   "sensor are skipped, rule strength is scaled by sensor confidence")
    extra_fields = ("rule_v", "rule_a")

    def __init__(self):
        self.v = 0.0
        self.a = 0.0

    @staticmethod
    def _strength(antecedent, inputs):
        terms, confidences = [], []
        for term in antecedent:
            options = term if isinstance(term, list) else [term]
            mus = []
            for channel, fuzzy_set in options:
                r = inputs.get(channel)
                if r is not None:
                    mus.append(trap(r.value, *INPUT_SETS[fuzzy_set]))
                    confidences.append(r.confidence)
            if not mus:
                return None  # needed sensor missing: rule does not apply
            terms.append(max(mus))
        return min(terms) * min(confidences)

    def _infer(self, rules, inputs):
        aggregated = [0.0] * len(UNIVERSE)
        best_strength, best_rule = 0.0, ""
        for name, weight, antecedent, consequent in rules:
            strength = self._strength(antecedent, inputs)
            if not strength:
                continue
            strength *= weight
            if strength > best_strength:
                best_strength, best_rule = strength, name
            mu = OUTPUT_MU[consequent]
            for i in range(len(UNIVERSE)):
                clipped = min(strength, mu[i])
                if clipped > aggregated[i]:
                    aggregated[i] = clipped
        area = sum(aggregated)
        if area < 1e-9:
            return None, ""
        return sum(x * m for x, m in zip(UNIVERSE, aggregated)) / area, best_rule

    def update(self, inputs, dt):
        v, rule_v = self._infer(VALENCE_RULES, inputs)
        a, rule_a = self._infer(AROUSAL_RULES, inputs)
        if v is not None:
            self.v = v
        if a is not None:
            self.a = a
        return self.v, self.a, {"rule_v": rule_v, "rule_a": rule_a}


# --------------------------------------------------------------------------- C: Kalman

class _Kalman1D:
    """Scalar Kalman filter with a mean-reverting (Ornstein-Uhlenbeck) process model:
    without observations the estimate drifts back to neutral and its uncertainty grows."""

    def __init__(self, q, tau):
        self.q = q          # process noise per second: how fast affect may change
        self.tau = tau      # seconds to relax towards neutral when no sensor reports
        self.x = 0.0
        self.p = 0.5

    def predict(self, dt):
        decay = math.exp(-dt / self.tau)
        self.x *= decay
        self.p = decay * decay * self.p + self.q * dt

    def update(self, z, r):
        k = self.p / (self.p + r)
        self.x += k * (z - self.x)
        self.p *= 1.0 - k


class KalmanFusion(FusionStrategy):
    """Each sensor channel is a noisy observation of a hidden (valence, arousal) state."""
    name = "kalman"
    description = ("Kalman filter fusion over time (after Glodek et al., 2013, MCS): hidden "
                   "valence/arousal with a mean-reverting process model; each fresh sensor "
                   "reading is an observation whose noise is estimated from the resting "
                   "baseline and inflated by low sensor confidence")
    extra_fields = ("var_v", "var_a")

    DEFAULT_NOISE = 0.1   # used until the baseline gives per-channel estimates

    def __init__(self, q=0.02, tau=30.0):
        self.valence = _Kalman1D(q, tau)
        self.arousal = _Kalman1D(q, tau)
        self.noise = {}

    def calibrate(self, noise_var):
        self.noise = {ch: clamp(var, 0.005, 1.0) for ch, var in noise_var.items()}

    def update(self, inputs, dt):
        self.valence.predict(dt)
        self.arousal.predict(dt)
        for channel, r in inputs.items():
            if not r.fresh:
                continue  # the same value again is not a new observation
            r_noise = self.noise.get(channel, self.DEFAULT_NOISE) / max(r.confidence, 0.05)
            (self.valence if channel.endswith("_v") else self.arousal).update(r.value, r_noise)
        return (clamp(self.valence.x), clamp(self.arousal.x),
                {"var_v": round(self.valence.p, 4), "var_a": round(self.arousal.p, 4)})


STRATEGIES = {cls.name: cls for cls in (WeightedFusion, FuzzyFusion, KalmanFusion)}
